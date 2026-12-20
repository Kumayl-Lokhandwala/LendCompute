"""Train a tiny character-level GPT on CPU, resumably.

When the machine's owner comes back, MeshCompute sends SIGTERM: we save a checkpoint and exit.
The job then resumes on the next free machine from $MESH_CHECKPOINT_DIR. Run locally with:
    python train.py --steps 200
"""
import argparse
import json
import os
import signal
import sys
import time
from pathlib import Path

import torch
import torch.nn.functional as F
from torch import nn

parser = argparse.ArgumentParser()
parser.add_argument("--steps", type=int, default=3000)
parser.add_argument("--batch", type=int, default=32)
parser.add_argument("--block", type=int, default=128)
parser.add_argument("--layers", type=int, default=4)
parser.add_argument("--heads", type=int, default=4)
parser.add_argument("--embd", type=int, default=128)
parser.add_argument("--lr", type=float, default=3e-4)
parser.add_argument("--eval-every", type=int, default=100)
parser.add_argument("--ckpt-every", type=int, default=250)
args = parser.parse_args()

torch.manual_seed(1337)
torch.set_num_threads(int(os.environ.get("MESH_CPUS", os.cpu_count() or 1)))
cache = Path(os.environ.get("MESH_CACHE_DIR", "."))
out_dir = Path(os.environ.get("MESH_OUTPUT_DIR", "out"))
ckpt_dir = Path(os.environ.get("MESH_CHECKPOINT_DIR", "checkpoint"))
out_dir.mkdir(parents=True, exist_ok=True)
ckpt_dir.mkdir(parents=True, exist_ok=True)

text_file = cache / "input.txt" if (cache / "input.txt").exists() else Path("corpus.txt")
text = text_file.read_text(encoding="utf-8")
chars = sorted(set(text))
stoi = {c: i for i, c in enumerate(chars)}
data = torch.tensor([stoi[c] for c in text], dtype=torch.long)
split = int(0.9 * len(data))
train_data, val_data = data[:split], data[split:]
print(f"training text: {text_file} ({len(text):,} chars, vocab {len(chars)})", flush=True)


def get_batch(source: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    ix = torch.randint(len(source) - args.block - 1, (args.batch,))
    x = torch.stack([source[i:i + args.block] for i in ix])
    y = torch.stack([source[i + 1:i + args.block + 1] for i in ix])
    return x, y


class Block(nn.Module):
    def __init__(self) -> None:
        super().__init__()
        self.ln1, self.ln2 = nn.LayerNorm(args.embd), nn.LayerNorm(args.embd)
        self.attn = nn.MultiheadAttention(args.embd, args.heads, batch_first=True)
        self.mlp = nn.Sequential(nn.Linear(args.embd, 4 * args.embd), nn.GELU(), nn.Linear(4 * args.embd, args.embd))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        length = x.size(1)
        mask = torch.triu(torch.ones(length, length, dtype=torch.bool), diagonal=1)
        h = self.ln1(x)
        x = x + self.attn(h, h, h, attn_mask=mask, need_weights=False)[0]
        return x + self.mlp(self.ln2(x))


class TinyGPT(nn.Module):
    def __init__(self, vocab: int) -> None:
        super().__init__()
        self.tok, self.pos = nn.Embedding(vocab, args.embd), nn.Embedding(args.block, args.embd)
        self.blocks = nn.Sequential(*[Block() for _ in range(args.layers)])
        self.ln, self.head = nn.LayerNorm(args.embd), nn.Linear(args.embd, vocab)

    def forward(self, idx, targets=None):
        x = self.tok(idx) + self.pos(torch.arange(idx.size(1)))
        logits = self.head(self.ln(self.blocks(x)))
        loss = None if targets is None else F.cross_entropy(logits.view(-1, logits.size(-1)), targets.view(-1))
        return logits, loss

    @torch.no_grad()
    def generate(self, idx: torch.Tensor, count: int) -> torch.Tensor:
        for _ in range(count):
            logits, _ = self(idx[:, -args.block:])
            idx = torch.cat([idx, torch.multinomial(F.softmax(logits[:, -1, :], dim=-1), 1)], dim=1)
        return idx


model = TinyGPT(len(chars))
optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr)
params = sum(p.numel() for p in model.parameters())
step = 0
checkpoint = ckpt_dir / "ckpt.pt"
if checkpoint.exists():
    # weights_only=True: a checkpoint from another machine can carry tensors, not executable pickles.
    state = torch.load(checkpoint, weights_only=True)
    model.load_state_dict(state["model"])
    optimizer.load_state_dict(state["optimizer"])
    step = int(state["step"])
    print(f"resumed from checkpoint at step {step}", flush=True)
print(f"model: {params / 1e6:.2f}M parameters, {torch.get_num_threads()} threads", flush=True)


def save_checkpoint() -> None:
    temp = checkpoint.with_suffix(".tmp")
    torch.save({"model": model.state_dict(), "optimizer": optimizer.state_dict(), "step": step}, temp)
    os.replace(temp, checkpoint)  # atomic: a sync never sees a half-written file


@torch.no_grad()
def estimate_loss() -> float:
    model.eval()
    losses = [model(*get_batch(val_data))[1].item() for _ in range(10)]
    model.train()
    return sum(losses) / len(losses)


stop_requested = False


def request_stop(*_: object) -> None:
    global stop_requested
    stop_requested = True


signal.signal(signal.SIGTERM, request_stop)
started, val_loss = time.time(), float("nan")
while step < args.steps:
    if stop_requested:
        save_checkpoint()
        print(f"stopping at step {step}: checkpoint saved, will resume elsewhere", flush=True)
        sys.exit(0)
    x, y = get_batch(train_data)
    _, loss = model(x, y)
    optimizer.zero_grad(set_to_none=True)
    loss.backward()
    optimizer.step()
    step += 1
    if step % args.eval_every == 0 or step == args.steps:
        val_loss = estimate_loss()
        rate = step / max(time.time() - started, 1e-9)
        print(f"step {step:5d}/{args.steps}  train {loss.item():.3f}  val {val_loss:.3f}  ({rate:.1f} steps/s)",
              flush=True)
    if step % args.ckpt_every == 0:
        save_checkpoint()

model.eval()
sample = "".join(chars[i] for i in model.generate(torch.zeros((1, 1), dtype=torch.long), 400)[0].tolist())
torch.save(model.state_dict(), out_dir / "model.pt")
(out_dir / "vocab.json").write_text(json.dumps(chars))
(out_dir / "sample.txt").write_text(sample, encoding="utf-8")
(out_dir / "result.json").write_text(json.dumps({"steps": step, "val_loss": val_loss, "parameters": params}))
print("\n--- sample ---\n" + sample, flush=True)
