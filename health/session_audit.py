#!/usr/bin/env python3
"""Refresh the session audit: dump state.db sessions (title + first user msg + cwd + model),
categorize, write CSV + headline stats. Run weekly (or wire as no_agent cron).
Usage: python3 session_audit.py [outdir]"""
import sqlite3, os, sys, re, csv
from collections import Counter

HOME = os.path.expanduser("~")
DB = os.path.join(HOME, ".hermes", "state.db")
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HOME, "Documents", "AI_Dev", "AI_Development", "AUDIT")

# (category, pattern) — first match wins. Checked against title+first-user-msg+cwd ONLY (never model name).
CATS = [
 ("harness-engineering", r"harness|tool[- ]slimmer|tool slimming|context (length|window)|compress|system prompt|SOUL\.md|AGENTS\.md|max.?tokens|reasoning[_ ]effort|provider|config\.yaml|model catalog|fallback|toolset|tool call|tool result|token budget|prune|browser use|desktop (dom|plugin)|slash.?command"),
 ("agent-loops", r"\bloop\b|universal.?loop|task.?auto.?add|goal loop|self.?(correction|repair|verification)|feedback loop|watchdog|autonomous|semi.autonomous|oversight|auditor|\bpulse\b|watchlist|kanban|task list|todo list|master task"),
 ("agent-development", r"subagent|delegat|orchestrat|multi.?agent|worker|dispatch|hermes (agent|config|cli|tool|api|scripts)|pi.?agent|agent framework|crew|langgraph|swarm|pipeline.agent|harness|dgx|mac mini|mac studio|remote.*ssh|ssh.*remote|hotspot|tailscale"),
 ("skills", r"skill[- ]?(forge|factory|library|system|management|authoring)|create.{0,20}skill|new skill|\.skill\.md|unused skills|installed.*skills"),
 ("scripting-pipelines", r"script|\.sh\b|\.py\b|bash|cron|automation|workflow|scrap(e|ed|ing)|instagram|reel|fathom|transcript|ocr|vision|youtube|tesseract|plotter|render|mcp\b|autoresearch|knowledge (base|loop)|wiki|vault|memory (store|health|ruleset|structure)|obsidian|pipelin(e|ing) (agent|packaging|analysis)|analysis pipeline|session (audit|librarian|close)|handoff|watchdog|autopilot|automation health"),
 ("models-compute", r"vllm|ollama|gguf|quantiz|fine.?tun|lora|checkpoints?|embedding|\brag\b|vector|huggingface|llama|qwen|nemotron|grok|glm|kimi|step.?fun|gemini|claude|mistral|\bphi\b|deepseek|nvidia|spark|80b|\b27b\b|\b35b\b|\b4b\b|benchmark|\beval\b|latency|token/s|inference|tensorfold|local (ai|llm|build)|open rack|modular local|dgx"),
]
def cat(title, first, cwd):
    hay = f"{title} {first} {cwd}".lower()
    for c, p in CATS:
        if re.search(p, hay, re.I): return c
    return "non-ai-dev"

con = sqlite3.connect(DB)
q = """SELECT s.id, datetime(s.started_at,'unixepoch','localtime'), COALESCE(s.title,''),
       COALESCE(s.cwd,''), s.model, s.message_count, s.tool_call_count,
       s.input_tokens+s.output_tokens, COALESCE(s.actual_cost_usd,0),
       COALESCE((SELECT substr(REPLACE(REPLACE(m.content,char(10),' '),char(9),' '),1,160)
                 FROM messages m
                 WHERE m.session_id=s.id AND m.role='user'
                   AND m.rowid=(SELECT MIN(rowid) FROM messages
                                WHERE session_id=s.id AND role='user')),'')
FROM sessions s WHERE s.message_count>=8"""
rows = con.execute(q).fetchall()
os.makedirs(OUT, exist_ok=True)
path = os.path.join(OUT, "sessions-classified.csv")
with open(path, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["session_id","started_local","title","cwd","model","messages","tool_calls","total_tokens","cost_usd","category","first_user_msg"])
    for r in rows:
        w.writerow(list(r[:9]) + [cat(r[2], r[9], r[3]), r[9]])
c = Counter(cat(r[2], r[9], r[3]) for r in rows)
print("audited", len(rows), "sessions ->", path)
print(dict(c))
print("total tokens:", f"{sum(r[7] for r in rows):,}")
