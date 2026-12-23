"""Dienst-Einstiegspunkt ``jarvis-core``: verdrahtet Komponenten aus config/jarvis.example.yaml.

    JARVIS_CONFIG=config/jarvis.example.yaml python -m jarvis.app

Secret-Referenzen: ``env:NAME`` liest eine Umgebungsvariable. ``vault:<pfad>#<feld>`` wird im Referenzcode
über die Umgebungsvariable ``JARVIS_SECRET_<PFAD>_<FELD>`` aufgelöst (Großbuchstaben, / -> _); im Betrieb
ersetzt ein Vault-Client (z. B. hvac) diese Funktion.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
from collections.abc import AsyncIterator, Coroutine
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from .agenda import CalendarService, day_plan_entries, register_calendar_capabilities
from .api import Container, create_app
from .capabilities import register_memory_capabilities
from .connectors.homeassistant import state_changed_to_event
from .context import ContextBuilder, Situation
from .errors import CircuitBreaker, JarvisError
from .events import InMemoryEventBus, RedisStreamEventBus, new_id
from .fastpath import FastPath
from .info import InfoConfig, register_info_capabilities
from .llm.ollama import OllamaProvider
from .llm.router import ModelRouter
from .llm_settings import LLMSettings
from .logging_setup import configure_logging
from .mail import MailConfig, MailReader, register_mail_capabilities
from .memory import InMemoryMemoryStore, MemoryService, OllamaEmbedder, RankingWeights, SqliteMemoryStore
from .orchestrator import ConfirmationStore, Orchestrator, TurnRequest
from .pc import AgentHub, register_pc_capabilities, resolve_recipient
from .devices import LAN_PORT, DeviceRegistry, ensure_certificate
from .protocols import ProtocolStore
from .rooms import WakeArbiter, register_room_capabilities
from .smarthome import SmartHome
from .patterns import PatternLearner, action_call, describe, run_routines
from .sysmon import register_sysmon_capabilities
from .voice.local import create_local_speech
from .insight import Lessons, Preferences, personal_tests
from .voice.speaker import SpeakerBook
from .doorwatch import DoorWatch
from .proactive import Proactive
from .skills import register_assistant_capabilities
from .timers import Alarm, AlarmScheduler, Notifier, register_timer_capabilities
from .persona import Persona
from .policy import PolicyContext, PolicyEngine, Principal
from .backup import make_backup
from .calc import register_calc_capabilities
from .lists import ListStore, register_list_capabilities
from .modelcompare import TESTS, compare_models
from .activity import ActivityLog
from .selftrain import ClipStore, SelfTrainer, register_selftrain_capabilities
from .learning import learned_vocabulary
from .learning import Habits, History, LearnedCommands, SpeechFixes, TrainingLog, register_learning_capabilities
from .language import register_language_capabilities
from .radio import RadioMemory, register_radio_capabilities
from .feedback import FeedbackStore
from .rules import RuleService, register_rule_capabilities
from .selftest import run_selftest
from .tools import Capability, InvocationContext, ToolRegistry
from .userdocs import DocIndex, knowledge_folder, register_knowledge_capabilities
from .watchers import WatchService, register_watch_capabilities
from .websearch import WebSearch, register_web_capabilities

log = logging.getLogger(__name__)

def resolve_ref(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    if value.startswith("env:"):
        return os.environ.get(value[4:])
    if value.startswith("vault:"):
        name = "JARVIS_SECRET_" + re.sub(r"[^A-Z0-9]+", "_", value[6:].upper()).strip("_")
        return os.environ.get(name)
    return value


def build(config_path: Path) -> tuple[Container, list[Coroutine[Any, Any, None]]]:
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    root = config_path.resolve().parent.parent  # Pfade in der Konfiguration sind relativ zum Repo
    tz = ZoneInfo(cfg["system"]["timezone"])
    background: list[Coroutine[Any, Any, None]] = []

    # Datenordner: Timer, Termine, Modellwahl, Smart-Home-Zugang (Docker: Volume „jarvis-data“)
    data_dir = Path(os.environ.get("JARVIS_DATA_DIR") or (root / "data"))
    # JARVIS als Programm ohne Docker: kein Redis, Ollama auf diesem PC (JARVIS_BUS=memory, JARVIS_OLLAMA_URL)
    ollama_url = os.environ.get("JARVIS_OLLAMA_URL") or None

    bus_cfg = cfg["bus"]
    if (os.environ.get("JARVIS_BUS") or bus_cfg["backend"]) == "redis_streams":
        bus: Any = RedisStreamEventBus(bus_cfg["url"], prefix=bus_cfg["stream_prefix"],
                                       group=bus_cfg["consumer_group"], max_len=bus_cfg["max_len"])
        background.append(bus.run(["input", "sensor", "webhook", "schedule"]))
    else:
        bus = InMemoryEventBus()

    registry = ToolRegistry()
    # Smart Home: Home Assistant wird gesucht und in der Oberfläche verbunden (Zahnrad → Smart Home). Ein Token in
    # deploy/.env (JARVIS_SECRET_KV_JARVIS_HOMEASSISTANT_TOKEN, Adresse JARVIS_HA_URL) gilt weiterhin.
    ha_cfg = cfg.get("homeassistant") or {}

    # Lernende Routinen: jede Zustandsänderung steuerbarer Geräte wird protokolliert (data/patterns.db)
    learner = PatternLearner(data_dir / "patterns.db", tz=tz)

    doorwatch = DoorWatch()

    async def forward(data: dict[str, Any]) -> None:
        try:
            learner.observe(data)
        except Exception:
            log.warning("Nutzung nicht protokolliert", exc_info=True)
        try:  # Türklingel / Bewegung an der Tür: allen Erwachsenen Bescheid sagen (mit Kamerabild)
            if (door := doorwatch.notice(data, smarthome.cameras())) is not None:
                for p in tokens.values():
                    if p.role in ("admin", "adult") and p.actor.startswith("user:"):
                        await notifier.send(p.actor, {"type": "notification", "kind": "door", "id": new_id("ntf"),
                                                      "text": door[0], **({"camera": door[1]} if door[1] else {})})
        except Exception:
            log.warning("Tür-Hinweis fehlgeschlagen", exc_info=True)
        await bus.publish(state_changed_to_event(data))

    smarthome = SmartHome(path=data_dir / "home.json", registry=registry,
                          env_url=os.environ.get("JARVIS_HA_URL") or ha_cfg.get("websocket_url"),
                          env_token=resolve_ref(ha_cfg.get("token")), on_state_changed=forward)
    background.append(smarthome.run())

    emb_cfg = cfg["llm"]["embeddings"]
    mem_cfg = cfg["memory"]
    memory = MemoryService(
        # Langzeitgedächtnis in data/memory.db (übersteht Neustarts); memory.backend: memory = nur im Arbeitsspeicher
        SqliteMemoryStore(data_dir / "memory.db", dedup_similarity=mem_cfg["dedup_similarity"])
        if mem_cfg.get("backend", "sqlite") == "sqlite"
        else InMemoryMemoryStore(dedup_similarity=mem_cfg["dedup_similarity"]),
        OllamaEmbedder(ollama_url or emb_cfg["base_url"], emb_cfg["model"], keep_alive=emb_cfg.get("keep_alive", "24h")),
        RankingWeights(**mem_cfg["retrieval"]["weights"], half_life_days=mem_cfg["retrieval"]["half_life_days"]),
    )
    register_memory_capabilities(registry, memory)

    info_cfg = cfg.get("info") or {}
    home_location = os.environ.get("JARVIS_HOME_LOCATION") or info_cfg.get("home_location") or None
    if info_cfg.get("enabled", True):
        defaults = InfoConfig()
        register_info_capabilities(registry, InfoConfig(
            home_location=home_location,
            news_feeds=info_cfg.get("news_feeds") or defaults.news_feeds,
            wikipedia_language=info_cfg.get("wikipedia_language", defaults.wikipedia_language),
        ))

    web = None
    web_cfg = info_cfg.get("web_search") or {}
    if info_cfg.get("enabled", True) and web_cfg.get("enabled", True):
        web = WebSearch(searxng_url=os.environ.get("JARVIS_SEARXNG_URL") or web_cfg.get("searxng_url") or None,
                        region=web_cfg.get("region", "de-de"))
        register_web_capabilities(registry, web)
    if info_cfg.get("enabled", True):
        from .stocks import register_stock_capabilities

        register_stock_capabilities(registry)  # Börsenkurse (Stooq, ohne Schlüssel)

    assistant_cfg = cfg.get("assistant") or {}
    contacts = {**(assistant_cfg.get("contacts") or {}), **_named(os.environ.get("JARVIS_CONTACTS"), "@")}
    agents = AgentHub()
    pc_cfg = cfg.get("pc_agent") or {}
    pc_enabled = pc_cfg.get("enabled", True)
    if pc_enabled:
        register_pc_capabilities(
            registry, agents, web=web, contacts=contacts,
            search_url=pc_cfg.get("search_url", "https://www.google.com/search?q={query}"),
            mail_compose=os.environ.get("JARVIS_MAIL_COMPOSE") or pc_cfg.get("mail_compose", "mailto"))

    # Systemmonitor (PC-Agent oder dieser Rechner) und feste Systemaktionen (Freigabeliste, keine freien Befehle)
    register_sysmon_capabilities(registry, agents if pc_enabled else None)

    providers = cfg["llm"]["providers"]
    local_cfg = providers[cfg["llm"]["default_local"]]
    # JARVIS_LLM_MODEL (deploy/.env) überschreibt das Modell – start.sh wählt es passend zur Hardware
    local = OllamaProvider(base_url=ollama_url or local_cfg["base_url"],
                           model=os.environ.get("JARVIS_LLM_MODEL") or local_cfg["model"],
                           num_ctx=local_cfg["num_ctx"], timeout_s=local_cfg["timeout_s"],
                           keep_alive=local_cfg.get("keep_alive", "24h"))
    cloud = None
    cloud_cfg = providers.get(cfg["llm"]["default_cloud"]) or {}
    api_key = resolve_ref(cloud_cfg.get("api_key")) if cloud_cfg.get("type") == "anthropic" else None

    def make_cloud(key: str, model: str | None = None) -> Any:
        """Claude-Provider – beim Start aus deploy/.env, später auch mit einem Schlüssel aus der Oberfläche."""
        from .llm.claude import DEFAULT_MODEL, ClaudeProvider

        return ClaudeProvider(model=model or cloud_cfg.get("model") or DEFAULT_MODEL,
                              max_tokens=cloud_cfg.get("max_tokens", 64000),
                              default_effort=(cloud_cfg.get("effort") or {}).get("dialog", "medium"), api_key=key,
                              server_side_fallbacks=cloud_cfg.get("server_side_fallbacks", "default") == "default")

    if api_key:
        cloud = make_cloud(api_key)
    else:
        log.info("Cloud-LLM ohne API-Schlüssel – JARVIS arbeitet lokal (Schlüssel: Zahnrad → KI-Modell)")
    breaker = CircuitBreaker(**{k: v for k, v in cfg["router"]["cloud_circuit_breaker"].items()
                                if k in ("failure_threshold", "window_s", "cooldown_s")})
    router = ModelRouter(local=local, cloud=cloud, cloud_breaker=breaker,
                         fast_path_min_confidence=cfg["router"]["fast_path_min_confidence"])

    persona_cfg = cfg["persona"]
    persona = Persona.load(root / persona_cfg["files"][persona_cfg["active"]],
                           schema_path=root / "schemas" / "persona.schema.json")
    orchestrator = Orchestrator(
        registry=registry,
        policy=PolicyEngine.from_file(root / cfg["security"]["policies_file"]),
        context=ContextBuilder(persona=persona),
        audit=_audit_sink(),
        confirmations=ConfirmationStore(timeout_s=cfg["security"].get("confirmation_timeout_s", 60)),
        memory=memory,
        bus=bus,
        # Sofortbefehle ohne LLM („Öffne den Explorer“, Timer); Licht-Grammatiken brauchen Räume aus Home Assistant
        fast_path=FastPath({}, {}),
        app_resolver=agents.find_app if pc_enabled else None,
        recipient_resolver=lambda text: resolve_recipient(text, contacts),
        max_iterations=cfg["orchestrator"]["max_tool_iterations"],
        turn_timeout_s=cfg["orchestrator"]["turn_timeout_s"],
        session_idle_timeout_s=cfg["context"]["session_idle_timeout_s"],
    )

    # Entwicklungs-Tokens: JARVIS_DEV_TOKENS='{"<token>": {"actor": "user:owner", "role": "adult",
    # "trust": "trusted_user", "name": "Daniel"}}'. JARVIS_USER_NAME gilt für Tokens ohne eigenen Namen.
    default_name = (os.environ.get("JARVIS_USER_NAME") or "").strip() or None
    tokens = {tok: Principal(**{**p, "name": p.get("name") or default_name})
              for tok, p in json.loads(os.environ.get("JARVIS_DEV_TOKENS", "{}")).items()}
    # Raumgeräte (Tablets): eigene Tokens, im Heimnetz über HTTPS (JARVIS_LAN=on, Port JARVIS_LAN_PORT/8443)
    devices = DeviceRegistry(data_dir / "devices.json", tokens,
                             lan_enabled=os.environ.get("JARVIS_LAN", "").lower() in ("on", "1", "true", "yes"),
                             lan_port=int(os.environ.get("JARVIS_LAN_PORT") or LAN_PORT))

    def situation(principal: Principal, channel: str) -> Situation:
        # Nie die Actor-ID als Namen zeigen (daher kam „Alex“): ohne Namen spricht JARVIS nur mit „Sir“ an
        return Situation(now=datetime.now(tz), user_display=principal.name, area=principal.area, channel=channel,
                         location=home_location, home_state=smarthome.situation_lines())

    smarthome.fast_path = orchestrator.fast_path
    orchestrator.cameras = smarthome.cameras
    orchestrator.mood_enabled = os.environ.get("JARVIS_MOOD", "1") != "0"

    # Eigenes Weckwort („Reagiere auch auf Friday“): data/wake.json, erkannt über Whisper und im Browser
    from .voice import local as local_voice

    wake_file = data_dir / "wake.json"
    try:
        local_voice.EXTRA_WAKE[:] = [str(n) for n in json.loads(wake_file.read_text(encoding="utf-8"))][:5]
    except (OSError, ValueError):
        pass

    def add_wake_name(name: str) -> None:
        names = [n for n in local_voice.EXTRA_WAKE if n.lower() != name.lower()]
        local_voice.EXTRA_WAKE[:] = [*names, name][-5:]
        wake_file.write_text(json.dumps(local_voice.EXTRA_WAKE, ensure_ascii=False), encoding="utf-8")

    orchestrator.wake_names = add_wake_name

    def stt_prompt() -> str:
        """Wörterbuch für Whisper: Aktivierungswort, Name, Räume und Geräte – so schreibt es sie richtig."""
        words = ["Jarvis", *local_voice.EXTRA_WAKE, default_name or ""]
        if smarthome.index is not None:
            words += list(smarthome.index.areas.values()) + [d.name for d in smarthome.index.devices[:40]]
        words += learned_vocabulary(getattr(orchestrator, "speech_fixes", None), getattr(orchestrator, "learned", None))
        return ", ".join(dict.fromkeys(w for w in words if w))[:600]

    tts = _tts(cfg, data_dir)
    voice_engine = next((e for e in (tts, getattr(tts, "fallback", None)) if hasattr(e, "configure")), None)
    voice_file = data_dir / "voice.json"
    if voice_engine is not None:
        try:  # gewählte Stimme und Tempo vom letzten Mal
            saved_voice = json.loads(voice_file.read_text(encoding="utf-8"))
            voice_engine.configure(saved_voice.get("voice"), saved_voice.get("speed"))
        except (OSError, ValueError, JarvisError):
            pass

        async def voice_settings(args: dict[str, Any], ctx: InvocationContext) -> Any:
            from .voice.piper_local import VOICES

            names = [v for v, _ in VOICES]
            voice = args.get("voice")
            if args.get("next"):
                voice = names[(names.index(voice_engine.voice_name) + 1) % len(names)] if voice_engine.voice_name in names else names[0]
            speed = args.get("speed")
            if args.get("faster"):
                speed = voice_engine.length_scale - 0.1
            if args.get("slower"):
                speed = voice_engine.length_scale + 0.1
            if voice or speed is not None:
                voice_engine.configure(voice, speed)
                voice_file.write_text(json.dumps({"voice": voice_engine.voice_name, "speed": voice_engine.length_scale}),
                                      encoding="utf-8")
            label = dict(VOICES).get(voice_engine.voice_name, voice_engine.voice_name)
            return {"voice": voice_engine.voice_name, "label": label, "speed": round(voice_engine.length_scale, 2),
                    "voices": [{"name": n, "label": d} for n, d in VOICES]}

        registry.register(Capability(
            name="system.voice", domain="system", risk_class="R0", side_effects="reversible",
            description="Stimme und Sprechtempo von JARVIS: wechseln (voice/next), schneller/langsamer oder Tempo (speed 0,65–1,5).",
            input_schema={"type": "object", "additionalProperties": False, "properties": {
                "voice": {"type": "string", "maxLength": 60}, "next": {"type": "boolean"}, "faster": {"type": "boolean"},
                "slower": {"type": "boolean"}, "speed": {"type": "number", "minimum": 0.65, "maximum": 1.5}}},
            handler=voice_settings))
    else:
        async def no_voice(args: dict[str, Any], ctx: InvocationContext) -> Any:
            raise JarvisError("JRV-NFD-001", "Keine lokale Piper-Stimme aktiv",
                              user_message="Stimme und Tempo stelle ich nur mit der lokalen Piper-Stimme um. "
                                           "Wählen Sie sie im Zahnrad unter „Stimme & Hören“.")

        registry.register(Capability(
            name="system.voice", domain="system", risk_class="R0", description="Stimme und Sprechtempo von JARVIS.",
            input_schema={"type": "object"}, handler=no_voice))
    for engine in (tts, getattr(tts, "fallback", None)):
        if hasattr(engine, "warm_up"):
            background.append(engine.warm_up())  # lokale Piper-Stimme laden (beim ersten Start: Download)
    own_whisper = data_dir / "models" / "whisper-jarvis"
    speech = create_local_speech(stt_prompt, str(own_whisper) if (own_whisper / "model.bin").exists() else None)
    clips = ClipStore(data_dir / "voice", enabled=os.environ.get("JARVIS_KEEP_AUDIO", "1") != "0")
    orchestrator.speakers = SpeakerBook(data_dir / "speakers.json")
    if speech is not None:
        orchestrator.speakers.source = lambda: getattr(speech, "last_pcm", None)
        speech.recorder = clips.add  # gesprochene Sätze fürs Training der Spracherkennung
    if speech is not None and os.environ.get("JARVIS_STT", "").lower() == "local":
        # Standard ist die Erkennung des Browsers; Whisper lädt sonst erst, wenn jemand „Lokal“ wählt (/v1/audio)
        background.append(speech.warm_up())  # Modell laden (beim ersten Start: Download)
    container = Container(orchestrator=orchestrator, bus=bus, router=router, tokens=tokens,
                          webhook_secrets={}, situation=situation, agents=agents, tts=tts, smarthome=smarthome,
                          speech=speech)

    pc_enabled = registry.get("pc.open_app") is not None

    def probes() -> dict[str, str]:  # Systemstatus: nur, was tatsächlich geprüft wird
        llm = {"ready": "ok", "unknown": "ok", "loading": "loading", "missing_model": "missing",
               "unavailable": "unavailable"}.get(container.llm_status, "ok")
        components = {"sprachmodell": llm}
        if pc_enabled:
            components["pc_steuerung"] = "ok" if agents.connected else "disconnected"
        components["stimme"] = getattr(container.tts, "label", "ok") if container.tts is not None else "browser"
        if smarthome.credentials() is not None:
            components["smart_home"] = "ok" if smarthome.connected else "disconnected"
        return components

    # Timer, Erinnerungen, Kalender, E-Mail – Daten im Datenordner
    notifier = container.notifier = Notifier()

    async def announce(alarm: Alarm) -> None:
        style = orchestrator.style
        text = style.finalize(style.alarm_text(alarm.kind, alarm.label, duration_s=alarm.duration_s,
                                               due=alarm.due.astimezone(tz), late=alarm.late))
        message = {"type": "notification", "kind": alarm.kind, "id": alarm.id, "text": text}
        await notifier.send(alarm.actor, message, area=alarm.area)  # dort, wo er gestellt wurde
        if not alarm.actor.startswith("device:"):  # Küchen-Timer bleiben in der Küche
            await agents.notify("JARVIS", text)  # Windows-Hinweis, auch ohne offenes JARVIS-Fenster
        if alarm.label == "Aufstehen" and not alarm.late and os.environ.get("JARVIS_MORNING", "1") != "0":
            asyncio.create_task(morning(alarm.actor))  # Morgenroutine: Briefing, danach der Lieblingssender

    scheduler = AlarmScheduler(notify=announce, path=data_dir / "alarms.json")

    def known_rooms() -> dict[str, str]:  # Räume aus Home Assistant und von gekoppelten Geräten
        found = dict(smarthome.index.areas) if smarthome.index else {}
        for device in devices.devices:
            if device.get("area"):
                found.setdefault(device["area"], device.get("area_name") or device["area"])
        return found

    register_room_capabilities(registry, notifier, known_rooms)
    container.wake = WakeArbiter()
    register_timer_capabilities(registry, scheduler, tz)
    background.append(scheduler.run())
    cal_cfg = assistant_cfg.get("calendar") or {}
    remote_calendar = None
    if os.environ.get("JARVIS_CALDAV_URL") and os.environ.get("JARVIS_CALDAV_USER"):
        from .caldav import CalDav

        try:  # Nextcloud, iCloud, mailbox.org …: Termine dort eintragen und lesen (App-Passwort)
            remote_calendar = CalDav(os.environ["JARVIS_CALDAV_URL"], os.environ["JARVIS_CALDAV_USER"],
                                     os.environ.get("JARVIS_CALDAV_PASSWORD", ""), tz=tz,
                                     name=os.environ.get("JARVIS_CALDAV_NAME") or "Online-Kalender")
        except ValueError as exc:
            log.warning("CalDAV nicht aktiviert: %s", exc)
    calendar = CalendarService(tz=tz, path=data_dir / "calendar.json", scheduler=scheduler,
                               ics={**(cal_cfg.get("ics") or {}), **_named(os.environ.get("JARVIS_CALENDAR_ICS"), "://")},
                               remind_minutes=int(cal_cfg.get("remind_minutes", 15)), remote=remote_calendar)
    register_calendar_capabilities(registry, calendar)
    mail_host = os.environ.get("JARVIS_MAIL_IMAP_HOST") or (assistant_cfg.get("mail") or {}).get("imap_host")
    if mail_host and os.environ.get("JARVIS_MAIL_USER") and os.environ.get("JARVIS_MAIL_PASSWORD"):
        register_mail_capabilities(registry, MailReader(MailConfig(
            mail_host, os.environ["JARVIS_MAIL_USER"], os.environ["JARVIS_MAIL_PASSWORD"],
            port=int(os.environ.get("JARVIS_MAIL_IMAP_PORT") or 993))))

    async def calendar_entries(day: date, ctx: Any) -> list[str]:
        return await day_plan_entries(calendar, day)

    weather = registry.get("info.weather")
    orchestrator.activity = ActivityLog(data_dir / "activity.json")
    orchestrator.history = History(data_dir / "history.db")
    orchestrator.learned = LearnedCommands(data_dir / "learned.json")
    orchestrator.speech_fixes = SpeechFixes(data_dir / "speech_fixes.json")
    orchestrator.habits = Habits(data_dir / "habits.json")
    orchestrator.training = TrainingLog(data_dir / "training.jsonl")
    orchestrator.prefs = Preferences(data_dir / "preferences.json")
    orchestrator.lessons = Lessons(data_dir / "lessons.json")
    register_learning_capabilities(registry, orchestrator.history, memory.embedder.embed)
    register_assistant_capabilities(registry, probes=probes, weather=weather.handler if weather else None,
                                    calendar=calendar_entries, activity=orchestrator.activity)

    async def warm_up_local_model() -> None:
        """Lädt das lokale Modell beim Start und rechnet Regeln und Tools vorab durch, damit schon die erste
        Frage schnell beantwortet wird. Wiederholt, bis Ollama läuft und das Modell geladen ist."""
        static = orchestrator.context.system_prompt(Situation(now=datetime.now(tz)), []).static
        delay = 5.0
        while True:
            container.llm_status = "loading"
            try:
                await local.warm_up(static, registry.tool_specs())
            except JarvisError as exc:
                # user_message ist nur gesetzt, wenn das Modell fehlt (HTTP 404, „ollama pull …“)
                container.llm_status = "missing_model" if exc.user_message else "unavailable"
                log.info("lokales Modell noch nicht bereit (%s) – neuer Versuch in %.0f s", exc.detail, delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 15.0)
                continue
            container.llm_status = "ready"
            log.info("lokales Modell %s geladen und vorgewärmt", local.model)
            return

    # KI-Modell zur Laufzeit wählen (Zahnrad → KI-Modell): gespeicherte Auswahl gilt schon ab dem ersten Start
    container.llm_settings = LLMSettings(
        path=data_dir / "llm.json", router=router, local=local, env_key=api_key, cloud_options=cloud_cfg,
        make_cloud=make_cloud, warm_up=warm_up_local_model, status=lambda: container.llm_status)

    from .vision import VisionService

    # Sehen: Bildmodell über dasselbe Ollama; fehlt es, lädt JARVIS es beim ersten „Was siehst du?“ nach
    container.vision = VisionService(ollama_url or local_cfg["base_url"],
                                     on_missing_model=container.llm_settings.start_pull)
    background.append(warm_up_local_model())

    # Gelernte Routinen ausführen und neue Gewohnheiten einmal ankündigen
    routine_principal = Principal(actor="automation:routine", role="service", trust="household")
    adults = {p.actor for p in tokens.values() if p.role in ("admin", "adult")}

    async def run_routine(suggestion: Any) -> None:
        capability, arguments = action_call(suggestion)
        if orchestrator.registry.get(capability) is None or not smarthome.connected:
            return
        target = {"on": ("on", "heat", "auto", "heat_cool", "cool"), "off": ("off",), "open": ("open",),
                  "close": ("closed",)}[suggestion.action]
        if (smarthome.state(suggestion.entity_id) or {}).get("state") in target:
            return  # schon im Zielzustand
        record = await orchestrator.request_action(
            capability=capability, arguments=arguments, principal=routine_principal, correlation_id=new_id("cor"),
            session_id=None, via="automation", ctx=PolicyContext(now=datetime.now(tz)))
        log.info("Routine %s: %s", describe(suggestion), record.status)

    async def learn() -> None:
        names = {d.entity_id: d.name for d in smarthome.index.devices} if smarthome.index else {}
        learner.prune()
        for suggestion in learner.analyse(names):
            text = (f"Mir ist aufgefallen: Sie {describe(suggestion).replace(' (', ' – ').rstrip(')')}. "
                    "Soll ich das übernehmen? Zahnrad → Smart Home → Gelernte Routinen.")
            for actor in adults:
                await notifier.send(actor, {"type": "notification", "kind": "suggestion", "id": suggestion.id,
                                            "text": text})

    container.learner = learner
    orchestrator.protocols = container.protocols = ProtocolStore(data_dir / "protocols.json")

    async def tell(actor: str, text: str, kind: str = "watch", **extra: Any) -> None:
        await notifier.send(actor, {"type": "notification", "kind": kind, "id": new_id("ntf"), "text": text, **extra})

    async def fetch_html(url: str) -> str:  # Preis-Beobachter: Produktseite laden (ohne Cookies, normaler Browser-Kopf)
        response = await web._client.get(url, headers={"Accept-Language": "de-DE,de;q=0.9"})
        response.raise_for_status()
        return response.text

    watcher = WatchService(data_dir / "watchers.json", tell, fetch=fetch_html if web is not None else None)
    register_watch_capabilities(registry, watcher)
    background.append(watcher.run())

    def household() -> Principal | None:  # wer zeitgesteuerte Protokolle ausführt: der erste Erwachsene des Haushalts
        return next((p for p in tokens.values() if p.role in ("admin", "adult") and p.actor.startswith("user:")), None)

    # Von sich aus Bescheid sagen: Termine, Regen, volle Festplatte (Ruhezeit 22–7 Uhr; „Sag mir nicht mehr Bescheid“)
    async def proactive_tell(text: str) -> None:
        for p in tokens.values():
            if p.role in ("admin", "adult") and p.actor.startswith("user:"):
                await tell(p.actor, text, kind="proactive")

    async def proactive_weather() -> dict[str, Any] | None:
        who = household()
        place = home_location or (await orchestrator._home_from_memory(TurnRequest("", "proactive", who)) if who else None)
        cap = registry.get("info.weather")
        if not place or cap is None:
            return None
        return await cap.handler({"location": place}, InvocationContext(correlation_id="proactive", actor="system:proactive"))

    def proactive_disks() -> list[dict[str, Any]]:
        from .sysmon import local_snapshot

        return local_snapshot(0.0).get("disks") or []

    proactive = Proactive(data_dir / "proactive.json", proactive_tell, clock=lambda: datetime.now(tz),
                          events=calendar.between, weather=proactive_weather, disks=proactive_disks)
    orchestrator.proactive = proactive
    if os.environ.get("JARVIS_PROACTIVE", "1") != "0":
        background.append(proactive.run())

    async def morning(actor: str) -> None:
        """Nach dem Wecker: Protokoll „Morgenbriefing“ (Wetter, Termine, Nachrichten) und danach Musik.
        Wer das nicht will, löscht das Protokoll im Zahnrad – oder setzt JARVIS_MORNING=0."""
        await asyncio.sleep(25)  # erst klingeln und aufwachen lassen
        protocol = next((p for p in orchestrator.protocols.items if p.id == "morgenbriefing"), None)
        who = next((p for p in tokens.values() if p.actor == actor), None) or household()
        if protocol is None or who is None:
            return
        from .protocols import ProtocolMatch

        request = TurnRequest(text="Morgenbriefing", session_id="morning", principal=who)
        try:
            result = await orchestrator._run_protocol(ProtocolMatch(protocol), request, situation(who, "voice"),
                                                      unattended=True)
        except Exception:
            log.exception("Morgenroutine fehlgeschlagen")
            return
        await tell(who.actor, f"Guten Morgen. {result.text}", kind="protocol", card=result.card, then="Spiel Musik")

    async def run_scheduled(protocol: Any) -> None:
        who = household()
        if who is None:
            return
        from .protocols import ProtocolMatch

        request = TurnRequest(text=f"Protokoll {protocol.name}", session_id=f"schedule-{protocol.id}", principal=who)
        result = await orchestrator._run_protocol(ProtocolMatch(protocol), request, situation(who, "voice"), unattended=True)
        await tell(who.actor, result.text, kind="protocol", card=result.card)

    background.append(orchestrator.protocols.run_scheduled(lambda: datetime.now(tz), run_scheduled))

    # Fehlerberichte, Selbsttest, Sicherung, Anrede, Protokolle per Sprache, eigenes Wissen, Wenn-dann-Regeln
    orchestrator.feedback = container.feedback = FeedbackStore(data_dir / "feedback.jsonl")
    profile_path = data_dir / "profile.json"
    try:
        saved_address = json.loads(profile_path.read_text(encoding="utf-8")).get("address")
        if saved_address:
            orchestrator.style.address = saved_address
    except (OSError, ValueError):
        pass

    async def weather_now() -> Any:
        cap = registry.get("info.weather")
        if cap is None:
            raise JarvisError("JRV-NFD-001", "kein Wetterdienst")
        return await cap.handler({"days": 2}, InvocationContext(correlation_id="rules", actor="system:rules"))

    async def selftest(args: dict[str, Any], ctx: InvocationContext) -> Any:
        from .api import health_state

        async def health() -> dict[str, Any]:
            return health_state(container)

        checks = await run_selftest(provider=container.router.local, health=health, weather=weather_now, data_dir=data_dir)
        return {"checks": checks}

    async def backup(args: dict[str, Any], ctx: InvocationContext) -> Any:
        path, count = make_backup(data_dir)
        return {"path": str(path), "files": count}

    async def set_address(args: dict[str, Any], ctx: InvocationContext) -> Any:
        name = re.sub(r"\s+", " ", args["name"]).strip()[:20]
        orchestrator.style.address = name
        profile_path.write_text(json.dumps({"address": name}, ensure_ascii=False), encoding="utf-8")
        return {"name": name}

    async def protocol_create(args: dict[str, Any], ctx: InvocationContext) -> Any:
        ok, skipped = [], []
        for step in args["steps"]:
            (ok if orchestrator.fast_path and orchestrator.fast_path.match(step) else skipped).append(step)
        if not ok:
            raise JarvisError("JRV-VAL-002", "Kein Schritt verstanden",
                              user_message="Keinen dieser Schritte verstehe ich als Befehl – bitte so, wie Sie ihn sagen "
                                           "würden, etwa „Alle Lichter aus“.")
        protocol = orchestrator.protocols.save(None, args["name"], [], ok)
        return {"name": protocol.name, "steps": len(ok), "skipped": skipped}

    def simple_cap(name: str, domain: str, description: str, schema: dict[str, Any], handler: Any, risk: str = "R1") -> None:
        registry.register(Capability(name=name, domain=domain, risk_class=risk, side_effects="reversible",
                                     description=description, input_schema=schema, handler=handler, timeout_s=90.0))

    empty = {"type": "object", "additionalProperties": False, "properties": {}}
    simple_cap("system.selftest", "system", "Prüft sich selbst: Sprachmodell-Tempo, Grafikkarte, Bausteine, Speicher.", empty, selftest, "R0")
    simple_cap("system.backup", "system", "Sichert Gedächtnis, Protokolle, Beobachter und Regeln als ZIP (ohne Schlüssel).", empty, backup)
    simple_cap("assistant.set_address", "assistant", "Ändert die Anrede, z. B. „Boss“ statt „Sir“.",
               {"type": "object", "additionalProperties": False, "required": ["name"],
                "properties": {"name": {"type": "string", "minLength": 2, "maxLength": 20}}}, set_address, "R0")
    simple_cap("automation.protocol_create", "automation", "Legt ein Protokoll an: Name und Schritte (je ein Sofortbefehl).",
               {"type": "object", "additionalProperties": False, "required": ["name", "steps"], "properties": {
                   "name": {"type": "string", "maxLength": 40},
                   "steps": {"type": "array", "minItems": 1, "maxItems": 12, "items": {"type": "string", "maxLength": 120}}}},
               protocol_create, "R0")
    register_knowledge_capabilities(registry, DocIndex(knowledge_folder()))
    register_list_capabilities(registry, ListStore(data_dir / "lists.json"))
    register_calc_capabilities(registry)
    register_radio_capabilities(registry, memory=RadioMemory(data_dir / "radio.json"))
    register_language_capabilities(registry)

    async def model_compare(args: dict[str, Any], ctx: InvocationContext) -> Any:
        local = container.router.local
        if not hasattr(local, "_client"):
            raise JarvisError("JRV-NFD-001", "kein Ollama", user_message="Der Vergleich geht nur mit Ollama-Modellen.")

        def make(name: str) -> Any:
            return OllamaProvider(base_url=str(local._client.base_url), model=name, num_ctx=local.num_ctx,
                                  keep_alive=0, timeout_s=180.0)

        return {"models": await compare_models(local, registry, make)}

    async def evaluate_models(names: list[str]) -> dict[str, int]:
        local = container.router.local

        def make(name: str) -> Any:
            return OllamaProvider(base_url=str(local._client.base_url), model=name, num_ctx=local.num_ctx,
                                  keep_alive=0, timeout_s=180.0)

        # Prüfstand: die festen Aufgaben plus echte Befehle des Nutzers (nicht als falsch markiert)
        tests = [*TESTS, *personal_tests(data_dir / "training.jsonl")]
        return {r["model"]: r["correct"] for r in await compare_models(local, registry, make, names=names, tests=tests)}

    trainer = SelfTrainer(
        data_dir, clips=clips, fixes=lambda: dict(orchestrator.speech_fixes.data), evaluate=evaluate_models,
        activate_llm=container.llm_settings.use_local, current_llm=lambda: str(getattr(container.router.local, "model", "")),
        activate_whisper=(lambda path: speech.use_model(str(path))) if speech is not None else None,
        current_whisper=lambda: str(getattr(getattr(speech, "transcriber", None), "model_name", "medium")))
    container.selftrain = trainer
    background.append(trainer.nightly(lambda: datetime.now(tz)))

    async def nightly_reflection() -> None:
        """Gegen 2:30 Uhr: über den vergangenen Tag nachdenken (schnell, ohne Grafikkarten-Training)."""
        while True:
            now = datetime.now(tz)
            target = now.replace(hour=2, minute=30, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
            await asyncio.sleep((target - now).total_seconds())
            try:
                await orchestrator.reflect(container.router.local, (target - timedelta(days=1)).date())
            except Exception:
                log.warning("Nächtliches Nachdenken fehlgeschlagen", exc_info=True)

    if os.environ.get("JARVIS_REFLECT", "1") != "0":
        background.append(nightly_reflection())
    register_selftrain_capabilities(registry, trainer)

    registry.register(Capability(
        name="system.model_compare", domain="system", risk_class="R0", timeout_s=900.0,
        description="Vergleicht die installierten lokalen Modelle (Tempo und richtige Werkzeugwahl) – dauert einige Minuten.",
        input_schema=empty, handler=model_compare))
    rules = RuleService(data_dir / "rules.json", tell, lambda: weather_now(),
                        online=lambda actor: bool(notifier.listeners.get(actor)))
    register_rule_capabilities(registry, rules)
    background.append(rules.run(lambda: datetime.now(tz)))
    container.devices = devices
    container.calendar = calendar
    container.memory = memory
    background.append(run_routines(learner, run_routine, learn))
    return container, background


def _named(value: str | None, marker: str) -> dict[str, str]:
    """„Mama=mama@example.de; Max=max@example.de“ bzw. „Arbeit=https://…, https://…“ -> {Name: Wert}.
    Einträge ohne Namen werden durchnummeriert; ``marker`` erkennt den Wert (Adressen enthalten selbst „=“)."""
    out: dict[str, str] = {}
    for number, item in enumerate(re.split(r"[;,\n]\s*(?=[^;,\n]*" + re.escape(marker) + ")", value or ""), 1):
        item = item.strip().strip(",;")
        if not item:
            continue
        name, sep, rest = item.partition("=")
        if sep and marker not in name and marker in rest:
            out[name.strip()] = rest.strip()
        elif marker in item:
            out[f"Kalender {number}"] = item
    return out


def _tts(cfg: dict[str, Any], data_dir: Path | None = None) -> Any:
    """JARVIS-Stimme: Azure Speech (Conrad), wenn ein Schlüssel hinterlegt ist, sonst bzw. als Rückfall Piper.
    JARVIS_PIPER=local: Piper im eigenen Prozess (Programm ohne Docker), Stimme im Datenordner."""
    tts_cfg = (cfg.get("voice") or {}).get("tts") or {}
    piper = None
    mode = os.environ.get("JARVIS_PIPER", "").lower()
    if mode == "local":
        try:
            import piper as _piper  # noqa: F401  – optionales Extra „voice-local“
        except ImportError:
            log.info("Lokale Piper-Stimme aus: Paket 'piper-tts' fehlt")
        else:
            from .voice.piper_local import LocalPiperTTS

            piper = LocalPiperTTS((data_dir or Path("data")) / "voices")
    elif tts_cfg.get("uri") and mode not in ("off", "0", "false"):
        try:
            import wyoming  # noqa: F401  – optionales Extra „voice“
        except ImportError:
            log.info("Piper deaktiviert: Paket 'wyoming' fehlt")
        else:
            from urllib.parse import urlsplit

            from .voice.pipeline import WyomingTTS

            parts = urlsplit(tts_cfg["uri"])
            piper = WyomingTTS(parts.hostname or "wyoming-piper", parts.port or 10200)

    cloud_cfg = tts_cfg.get("cloud") or {}
    key, region = resolve_ref(cloud_cfg.get("key")), resolve_ref(cloud_cfg.get("region"))
    if cloud_cfg.get("provider") != "azure" or not key or not region:
        return piper
    from .voice.cloud import AzureTTS, FallbackTTS

    try:
        azure = AzureTTS(key, region.strip().lower(), voice=os.environ.get("JARVIS_TTS_VOICE") or cloud_cfg.get(
            "voice", "de-DE-ConradNeural"), rate=cloud_cfg.get("rate", "-4%"), pitch=cloud_cfg.get("pitch", "-3%"))
    except ValueError as exc:
        log.warning("Azure-Stimme nicht aktiviert: %s", exc)
        return piper
    log.info("JARVIS-Stimme: Azure %s%s", azure.voice, " (Rückfall: Piper)" if piper else "")
    return FallbackTTS(azure, piper) if piper else azure


def _audit_sink() -> Any:
    from .orchestrator import MemoryAuditSink

    return MemoryAuditSink()  # Betrieb: Postgres-Sink (INSERT INTO jarvis.audit_log …)


def main() -> None:
    import uvicorn

    configure_logging("jarvis-core", os.environ.get("JARVIS_LOG_LEVEL", "INFO"))
    config_path = Path(os.environ.get("JARVIS_CONFIG", "config/jarvis.example.yaml"))
    container, background = build(config_path)
    app = create_app(container)

    @contextlib.asynccontextmanager
    async def lifespan(_: Any) -> AsyncIterator[None]:
        tasks = [asyncio.create_task(job) for job in background]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()

    app.router.lifespan_context = lifespan
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    local = uvicorn.Config(app, host=os.environ.get("JARVIS_HOST") or cfg["api"]["host"],
                           port=int(os.environ.get("JARVIS_PORT") or cfg["api"]["port"]))
    registry = container.devices
    if registry is None or not registry.lan_enabled:
        uvicorn.Server(local).run()
        return
    # Zusätzlich im Heimnetz über HTTPS (Tablets brauchen HTTPS für Mikrofon und Kamera); ein Event-Loop, eine App
    cert, key = ensure_certificate(registry.path.parent / "tls")
    lan = uvicorn.Config(app, host="0.0.0.0", port=registry.lan_port, ssl_certfile=str(cert), ssl_keyfile=str(key),
                         lifespan="off")
    log.info("Im Heimnetz erreichbar: %s", ", ".join(registry.lan_urls()) or f"Port {registry.lan_port}")

    async def serve_both() -> None:
        await asyncio.gather(uvicorn.Server(local).serve(), uvicorn.Server(lan).serve())

    asyncio.run(serve_both())


if __name__ == "__main__":
    main()
