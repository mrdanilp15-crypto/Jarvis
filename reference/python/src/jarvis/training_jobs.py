"""Trainingsprozesse – laufen in der Trainings-Umgebung (PyTorch + CUDA), nicht im JARVIS-Server.

    python -m jarvis.training_jobs llm --data llm.jsonl --out <ordner> [--base <hf-modell>]
    python -m jarvis.training_jobs speech --data speech.jsonl --out <ordner>

Meldet sich zeilenweise: ``PROGRESS 0.42``, ``MESSAGE …`` und am Ende ``RESULT {json}``. Nur Standardbibliothek
auf oberster Ebene – die schweren Pakete werden erst im jeweiligen Job geladen.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any


def say(kind: str, value: Any) -> None:
    print(f"{kind} {value}", flush=True)


def result(data: dict[str, Any]) -> None:
    print("RESULT " + json.dumps(data, ensure_ascii=False), flush=True)


def load(path: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


# ----------------------------------------------------------------------------------------------- Sprachmodell
def train_llm(data: str, out: str, base: str, epochs: int = 2) -> None:
    import torch
    from datasets import Dataset
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import (AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, Trainer, TrainerCallback,
                              TrainingArguments)

    if not torch.cuda.is_available():
        result({"error": "Keine NVIDIA-Grafikkarte mit CUDA gefunden."})
        return
    say("MESSAGE", "Lade das Basismodell (beim ersten Mal ca. 6 GB Download) …")
    tokenizer = AutoTokenizer.from_pretrained(base)
    tokenizer.pad_token = tokenizer.pad_token or tokenizer.eos_token
    model = AutoModelForCausalLM.from_pretrained(
        base, device_map="auto", torch_dtype=torch.bfloat16,
        quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                               bnb_4bit_compute_dtype=torch.bfloat16))
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    model = get_peft_model(model, LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, task_type="CAUSAL_LM",
                                             target_modules=["q_proj", "k_proj", "v_proj", "o_proj"]))
    rows = load(data)

    def encode(row: dict[str, Any]) -> dict[str, Any]:
        text = tokenizer.apply_chat_template(row["messages"], tokenize=False)
        ids = tokenizer(text, truncation=True, max_length=768)["input_ids"]
        return {"input_ids": ids, "labels": list(ids)}

    dataset = Dataset.from_list(rows).map(encode, remove_columns=["messages"])

    def collate(batch: list[dict[str, Any]]) -> dict[str, Any]:
        width = max(len(b["input_ids"]) for b in batch)
        pad = tokenizer.pad_token_id
        ids = [b["input_ids"] + [pad] * (width - len(b["input_ids"])) for b in batch]
        labels = [b["labels"] + [-100] * (width - len(b["labels"])) for b in batch]
        mask = [[1] * len(b["input_ids"]) + [0] * (width - len(b["input_ids"])) for b in batch]
        return {"input_ids": torch.tensor(ids), "labels": torch.tensor(labels), "attention_mask": torch.tensor(mask)}

    class Progress(TrainerCallback):
        def on_step_end(self, args, state, control, **kwargs):  # noqa: ANN001
            if state.max_steps:
                say("PROGRESS", round(state.global_step / state.max_steps, 3))

    say("MESSAGE", f"Trainiere mit {len(rows)} Gesprächen …")
    trainer = Trainer(model=model, train_dataset=dataset, data_collator=collate, callbacks=[Progress()],
                      args=TrainingArguments(output_dir=str(Path(out) / "work"), num_train_epochs=epochs,
                                             per_device_train_batch_size=1, gradient_accumulation_steps=8,
                                             learning_rate=2e-4, bf16=True, logging_steps=10, save_strategy="no",
                                             report_to=[], optim="paged_adamw_8bit"))
    trainer.train()
    model.save_pretrained(str(Path(out) / "adapter"))
    result({"adapter": str(Path(out) / "adapter"), "examples": len(rows)})


# ----------------------------------------------------------------------------------------------- Spracherkennung
def train_speech(data: str, out: str, base: str = "openai/whisper-small", current: str = "medium", epochs: int = 3) -> None:
    import numpy as np
    import soundfile as sf
    import torch
    from transformers import WhisperForConditionalGeneration, WhisperProcessor

    if not torch.cuda.is_available():
        result({"error": "Keine NVIDIA-Grafikkarte mit CUDA gefunden."})
        return
    rows = load(data)
    random.Random(7).shuffle(rows)
    holdout, train = rows[: max(5, len(rows) // 10)], rows[max(5, len(rows) // 10):]
    say("MESSAGE", "Lade Whisper small …")
    processor = WhisperProcessor.from_pretrained(base, language="german", task="transcribe")
    model = WhisperForConditionalGeneration.from_pretrained(base).to("cuda")
    model.generation_config.language, model.generation_config.task = "german", "transcribe"

    def features(path: str) -> Any:
        audio, rate = sf.read(path, dtype="float32")
        return processor(audio, sampling_rate=rate, return_tensors="pt").input_features.to("cuda")

    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-5)
    model.train()
    steps, total = 0, epochs * len(train)
    for _ in range(epochs):
        random.shuffle(train)
        for row in train:
            labels = processor.tokenizer(row["text"], return_tensors="pt").input_ids.to("cuda")
            loss = model(input_features=features(row["audio"]), labels=labels).loss
            loss.backward()
            optimizer.step()
            optimizer.zero_grad()
            steps += 1
            if steps % 5 == 0:
                say("PROGRESS", round(steps / total * 0.9, 3))
    hf_dir = Path(out).with_name(Path(out).name + "-hf")
    model.save_pretrained(hf_dir)
    processor.save_pretrained(hf_dir)
    say("MESSAGE", "Wandle für faster-whisper um …")
    import ctranslate2.converters as conv

    conv.TransformersConverter(str(hf_dir), copy_files=["tokenizer.json", "preprocessor_config.json"]).convert(
        out, quantization="int8_float16", force=True)
    del model
    torch.cuda.empty_cache()
    # Vergleich wie im Betrieb: faster-whisper, bisheriges Modell gegen das neue, auf Sätzen, die nicht trainiert wurden
    from faster_whisper import WhisperModel

    def ct2_wer(name: str) -> float:
        engine = WhisperModel(name, device="cuda", compute_type="int8_float16")
        errors = words = 0
        for row in holdout:
            audio, _ = sf.read(row["audio"], dtype="float32")
            segments, _ = engine.transcribe(np.asarray(audio), language="de", beam_size=1)
            heard = " ".join(s.text for s in segments).lower().split()
            truth = row["text"].lower().split()
            errors += _edit_distance(heard, truth)
            words += max(1, len(truth))
        return errors / max(1, words)

    say("MESSAGE", "Vergleiche alte und neue Spracherkennung …")
    before, after = ct2_wer(current), ct2_wer(out)
    result({"wer_base": round(before, 4), "wer_new": round(after, 4), "clips": len(rows)})


def _edit_distance(a: list[str], b: list[str]) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", choices=["llm", "speech"])
    parser.add_argument("--data", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--base")
    parser.add_argument("--current", default="medium")
    args = parser.parse_args(argv)
    try:
        if args.job == "llm":
            train_llm(args.data, args.out, args.base or "unsloth/Meta-Llama-3.1-8B-Instruct-bnb-4bit")
        else:
            train_speech(args.data, args.out, args.base or "openai/whisper-small", args.current)
    except Exception as exc:  # als Ergebnis melden statt still abzubrechen
        result({"error": f"{type(exc).__name__}: {exc}"})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
