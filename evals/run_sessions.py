#!/usr/bin/env python3
"""Run each eval case as a session of the Viz data builder managed agent.

  python evals/run_sessions.py                  # all cases
  python evals/run_sessions.py tool-mix         # one case

Writes evals/runs/<case>/: events.jsonl (full transcript), final.md (last agent
message), outputs/ (files the agent saved), meta.json (session id, usage, cost).

Tracing: with LANGSMITH_API_KEY set, the SDK's OpenTelemetry spans go to
LangSmith (project LANGSMITH_PROJECT, default "viz-data-builder"). The spans of
the agent's own turns (model requests, bash calls) come from Claude API tracing,
a Console setting; see evals/README.md.
"""
import json
import os
import sys
import time
from pathlib import Path

import anthropic

from cases import CASES, DATA, prompt_for

AGENT_ID = "agent_01DAifC6o6rGL9izPkM8g6E1"
BUDGET_CENTS = "400"  # hard cap per session: $4.00 list cost
OUT = Path(__file__).resolve().parent / "runs"


def tracer_provider():
    key = os.environ.get("LANGSMITH_API_KEY")
    if not key:
        return None
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    project = os.environ.get("LANGSMITH_PROJECT", "viz-data-builder")
    exporter = OTLPSpanExporter(
        endpoint="https://api.smith.langchain.com/otel/v1/traces",
        headers={"x-api-key": key, "Langsmith-Project": project},
    )
    provider = TracerProvider(resource=Resource.create({"service.name": "viz-data-builder-evals"}))
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    return provider


def environment_id(client):
    if os.environ.get("VIZ_ENVIRONMENT_ID"):
        return os.environ["VIZ_ENVIRONMENT_ID"]
    for s in client.beta.sessions.list(agent_id=AGENT_ID, limit=1, include_archived=True):
        return s.environment_id
    sys.exit("No earlier session of the agent found. Set VIZ_ENVIRONMENT_ID.")


def upload(client, name, cache={}):
    if name not in cache:
        with open(DATA / name, "rb") as f:
            cache[name] = client.beta.files.upload(file=(name, f, "text/plain")).id
    return cache[name]


def run_case(client, env_id, case):
    out = OUT / case["id"]
    (out / "outputs").mkdir(parents=True, exist_ok=True)
    files = case["files"] + ["data_dictionary.md"]
    session = client.beta.sessions.create(
        agent=AGENT_ID,
        environment_id=env_id,
        title=f"eval: {case['id']}",
        metadata={"eval_case": case["id"]},
        budget={"type": "limit", "max_list_cost": {"amount": BUDGET_CENTS, "currency": "USD"}},
        resources=[{"type": "file", "file_id": upload(client, f), "mount_path": f"/mnt/data/{f}"} for f in files],
    )
    print(f"[{case['id']}] {session.id}", flush=True)
    started = time.time()
    final_text, stop = "", None

    from opentelemetry import trace
    with trace.get_tracer("viz-evals").start_as_current_span(f"eval {case['id']}") as span:
        span.set_attribute("eval.case_id", case["id"])
        span.set_attribute("anthropic.session.id", session.id)
        with open(out / "events.jsonl", "w") as log, client.beta.sessions.events.stream(session.id) as stream:
            client.beta.sessions.events.send(
                session.id,
                events=[{"type": "user.message", "content": [{"type": "text", "text": prompt_for(case)}]}],
            )
            for event in stream:
                log.write(event.to_json(indent=None) + "\n")
                if event.type == "agent.message":
                    final_text = "".join(b.text for b in event.content if b.type == "text")
                elif event.type == "agent.tool_use":
                    print(f"  tool: {event.name}", flush=True)
                    if event.evaluated_permission == "ask":  # unattended: deny anything that needs a person
                        client.beta.sessions.events.send(
                            session.id,
                            events=[{"type": "user.tool_confirmation", "tool_use_id": event.id, "result": "deny"}],
                        )
                elif event.type == "session.status_idle" and event.stop_reason.type != "requires_action":
                    stop = event.stop_reason.type
                    break
                elif event.type == "session.status_terminated":
                    stop = "terminated"
                    break

    time.sleep(3)  # output files are indexed a moment after idle
    saved = []
    for f in client.beta.files.list(scope_id=session.id, betas=["managed-agents-2026-04-01"]):
        if f.downloadable:
            client.beta.files.download(f.id).write_to_file(out / "outputs" / Path(f.filename).name)
            saved.append(f.filename)
    (out / "final.md").write_text(final_text)
    s = client.beta.sessions.retrieve(session.id)
    meta = {
        "case": case["id"],
        "session_id": session.id,
        "stop_reason": stop,
        "wall_s": round(time.time() - started, 1),
        "outputs": saved,
        "usage": s.usage.to_dict() if s.usage else None,
        "console": f"https://platform.claude.com/workspaces/default/agents/sessions/{session.id}",
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    cost = (meta["usage"] or {}).get("list_cost", {}).get("amount")
    print(f"  done: {stop}, {meta['wall_s']} s, list cost {cost}, files {saved}", flush=True)
    return meta


def main():
    provider = tracer_provider()
    client = anthropic.Anthropic(open_telemetry={"traces": {"content_mode": "content"}} if provider else None)
    env_id = environment_id(client)
    wanted = set(sys.argv[1:])
    for case in CASES:
        if not wanted or case["id"] in wanted:
            run_case(client, env_id, case)
    if provider:
        provider.force_flush()


if __name__ == "__main__":
    main()
