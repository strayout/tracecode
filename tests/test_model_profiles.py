"""Real loopback HTTP requests, no external model, credentials or project writes."""
import json
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from tracecode.config import Settings
from tracecode.llm.base import LLMResponse
from tracecode.llm.openai_client import OpenAIRelayClient
from tracecode.server.model_api import ProfileClient, ProviderError
from tracecode.server.app import create_app
from tracecode.server.model_profiles import ProfileStore

API = "/api/model-profiles"
HEADERS = {"X-TraceCode-Client": "workbench"}
TOKEN = "test-only-private-token"


@pytest.fixture
def relay():
    yield from serve_relay()


def serve_relay():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, data, status=200, streaming=False):
            self.send_response(status)
            self.send_header("Content-Type", "text/event-stream" if streaming else "application/json")
            self.end_headers()
            payload = json.dumps(data)
            self.wfile.write((f"data: {payload}\n\ndata: [DONE]\n\n" if streaming else payload).encode())

        def do_GET(self):
            requests.append((self.path, self.headers.get("Authorization"), {}))
            self.reply({"data": [{"id": "a"}, {"id": "b"}, {"id": "a"}, {"id": TOKEN}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, self.headers.get("Authorization"), body))
            m = body["model"]
            if m == "bad":
                return self.reply({"error": {"message": TOKEN}}, 401)
            if m == "responses":
                return self.reply({"object": "response", "model": m, "id": "r", "status": "completed",
                                   "output": [{"type": "message", "role": "assistant", "content": [
                                       {"type": "output_text", "text": "response output", "annotations": []}]}],
                                   "usage": {"input_tokens": 8, "output_tokens": 2, "total_tokens": 10}})
            stream = bool(body.get("stream"))
            if m == "reader" and not any(msg["role"] == "tool" for msg in body["messages"]):
                call = {"id": "tc_read", "type": "function",
                        "function": {"name": "read_file", "arguments": json.dumps({"path": "main.py"})}}
                if stream:
                    call["index"] = 0
                delta = {"role": "assistant", "tool_calls": [call]}
                return self.reply({"id": "test", "model": m, "created": 1,
                                   "object": "chat.completion.chunk" if stream else "chat.completion",
                                   "choices": [{"index": 0, "delta" if stream else "message": delta,
                                                "finish_reason": "tool_calls"}]}, streaming=stream)
            text = {"role": "assistant", "content": "answer from " + m}
            self.reply({"id": "test", "object": "chat.completion.chunk" if stream else "chat.completion",
                        "model": m, "created": 1, "choices": [{"index": 0, "delta" if stream else "message": text,
                        "finish_reason": "stop"}], "usage": {"prompt_tokens": 10,
                        "completion_tokens": 2, "total_tokens": 12}}, streaming=stream)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profile"))
    monkeypatch.delenv("TRACECODE_DEFAULT_PROJECT_PATH", raising=False)
    cfg = Settings(db_path=tmp_path / "db", runs_dir=tmp_path / "runs", artifacts_dir=tmp_path / "art",
                   transcripts_dir=tmp_path / "tr", storage_backend="sqlite", event_bus="memory",
                   sandbox_backend="local_temp", model="env", openai_api_key="")
    app = create_app(settings=cfg)
    with TestClient(app, base_url="http://127.0.0.1:8799", client=("127.0.0.1", 12345), headers=HEADERS) as c:
        yield c


def add(client, base, models, **opts):
    body = dict(base_url=base, models=models, api_key=TOKEN, name="Test", **opts)
    r = client.post(API, json=body)
    assert r.status_code == 201, r.text
    assert TOKEN not in r.text and "api_key" not in r.text
    return r.json()


def test_local_only_and_no_secret_echo(client):
    assert client.get(API, headers={"X-TraceCode-Client": ""}).status_code == 403
    assert client.get(API, headers={"Host": "foreign.test"}).status_code == 403
    assert client.post(API, headers={"Origin": "https://foreign.test"}, json={}).status_code == 403
    for url in ["http://remote.test/v1", "https://user:pw@remote.test", "https://a/b?key="+TOKEN, "file:///etc"]:
        r = client.post(API, json=dict(base_url=url, api_key=TOKEN, models=["abc"]))
        assert r.status_code == 400 and TOKEN not in r.text
    r = client.post(API, json=dict(base_url="https://example.test/v1", api_key=TOKEN, models=[TOKEN]))
    assert r.status_code == 400 and TOKEN not in r.text


def test_discovery_comparison_and_storage(client, relay):
    base, requests = relay
    discovery = client.post(API+"/discover", json={"base_url": base+"/chat/completions/", "api_key": TOKEN})
    assert discovery.json() == {"models": ["a", "b"]}
    assert requests[0][:2] == ("/v1/models", "Bearer " + TOKEN)
    profiles = add(client, base, ["a", "bad"], input_rate=10, output_rate=20)
    profiles += add(client, base, ["responses"], api_mode="responses")
    ids = [p["id"] for p in profiles]
    listed = client.get(API)
    assert TOKEN not in listed.text and len(listed.json()["profiles"]) == 4
    if os.name == "nt":
        other = ProfileStore(client.app.state.settings)
        assert TOKEN.encode() not in other.path.read_bytes()
        assert other.resolve(ids[0]).api_key.get_secret_value() == TOKEN
    body = {"profile_ids": ids, "prompt": "same prompt"}
    r = client.post(API+"/compare", json=body)
    assert r.status_code == 200 and TOKEN not in r.text
    first, bad, last = r.json()
    assert first["text"] == "answer from a" and first["cost_cny"] == pytest.approx(0.00014)
    assert not bad["ok"] and last["text"] == "response output" and last["cost_cny"] is None
    assert all("tools" not in b and "same prompt" in json.dumps(b) for _, _, b in requests[1:])
    assert client.delete(API+"/"+ids[0]).status_code == 200
    assert client.post(API+"/compare", json=body).status_code == 400
    assert client.delete(API+"/default").status_code == 404
    assert len(requests) == 4


def wait_run(client, rid):
    for _ in range(350):
        loaded = client.app.state.store.load_full_run(rid)
        if loaded:
            return loaded[0]
        time.sleep(.1)
    pytest.fail("run did not finish")


def test_workspace_parallel_models_and_idempotency(client, relay, tmp_path):
    base, requests = relay
    repo = tmp_path / "demo"
    repo.mkdir()
    (repo / "main.py").write_text("value = 1\n")
    pid = client.post("/api/projects", json={"root_path": str(repo)}).json()["project_id"]
    profiles = add(client, base, ["a", "b"], input_rate=1, output_rate=2)
    url = "/api/workspace/runs"
    payload = dict(project_id=pid, prompt="Explain this project", mode="text", permission_mode="plan_readonly")
    def start(i, ident):
        return client.post(url, json=dict(**payload, model_profile_id=profiles[i]["id"], client_request_id=ident))

    assert client.post(url, json=payload).status_code == 400
    a, b = start(0, "request-A"), start(1, "request-B")
    assert a.status_code == b.status_code == 201
    assert start(1, "request-A").status_code == 409
    assert start(0, "request-A").json()["deduplicated"]
    for profile, response in zip(profiles, (a, b)):
        rid = response.json()["run_id"]
        trace = wait_run(client, rid)
        assert trace.model == profile["model"] and trace.model_binding.profile_id == profile["id"]
        assert trace.model_binding.input_rate == 1
        assert trace.final_summary == "answer from " + profile["model"], trace.error
        assert TOKEN not in client.get("/api/runs/"+rid).text
        assert TOKEN not in json.dumps(client.app.state.store.load_latest_checkpoint(rid))
    assert {r[2]["model"] for r in requests} == {"a","b"}
    assert all(path == "/v1/chat/completions" and auth == "Bearer "+TOKEN and body["tools"]
               for path, auth, body in requests)
    assert client.app.state.settings.model == "env"
    client.delete(API+"/"+profiles[0]["id"])
    assert start(0, "request-C").status_code == 400
    assert client.post("/api/runs/"+a.json()["run_id"]+"/resume").status_code == 409


def test_stream_and_raw_items_do_not_leak_secrets(client, monkeypatch):
    profile_id = add(client, "https://example.test/v1", ["a"])[0]["id"]
    model = ProfileClient(client.app.state.manager.profiles.resolve(profile_id))
    chunks = []

    def echo(self, messages, tools, *, on_text_delta=None):
        if on_text_delta:
            for chunk in ["start " + TOKEN[:5], TOKEN[5:10], TOKEN[10:] + " end t"]:
                on_text_delta(chunk)
            return LLMResponse(text="start " + TOKEN + " end t")
        return LLMResponse(raw_items=[{"text": TOKEN}])

    monkeypatch.setattr(OpenAIRelayClient, "generate", echo)
    try:
        result = model.generate([], [], on_text_delta=chunks.append)
        assert "".join(chunks) == result.text == "start [已隐藏] end t"
        with pytest.raises(ProviderError) as err:
            model.generate([], [])
        assert TOKEN not in str(err.value)
    finally:
        model.close()


def test_agent_returns_file_contents_to_selected_model(client, relay, tmp_path):
    base, requests = relay
    root = tmp_path / "read_only"
    root.mkdir()
    source = "value = 67491"
    (root / "main.py").write_text(source)
    project = client.post("/api/projects", json={"root_path": str(root)}).json()
    profile = add(client, base, ["reader"])[0]
    run = client.post("/api/workspace/runs", json={
        "project_id": project["project_id"], "prompt": "Read main.py and explain the variables",
        "mode": "text", "permission_mode": "plan_readonly", "model_profile_id": profile["id"],
    })
    trace = wait_run(client, run.json()["run_id"])
    assert trace.final_summary == "answer from reader", trace.error
    assert len(requests) == 2
    assert all(auth == "Bearer " + TOKEN and body["model"] == "reader" for _, auth, body in requests)
    tool_results = [msg for msg in requests[-1][2]["messages"] if msg["role"] == "tool"]
    assert tool_results[0]["tool_call_id"] == "tc_read"
    assert source in tool_results[0]["content"]


def test_same_model_at_distinct_endpoints(client, relay):
    other = serve_relay()
    try:
        second_base, second_calls = next(other)
        first_base, first_calls = relay
        first = add(client, first_base, ["a"])[0]
        second = client.post(API, json=dict(base_url=second_base, models=["a"], api_key=TOKEN+"2")).json()[0]
        ids = [second["id"], first["id"]]
        results = client.post(API+"/compare", json=dict(profile_ids=ids, prompt="test")).json()
        assert [r["profile_id"] for r in results if r["ok"]] == ids
        assert [auth for _, auth, _ in first_calls] == ["Bearer " + TOKEN]
        assert [auth for _, auth, _ in second_calls] == ["Bearer " + TOKEN + "2"]
    finally:
        other.close()


def test_launcher_only_reuses_compatible_service(monkeypatch):
    from scripts import launch_workbench

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        monkeypatch.setattr(launch_workbench, "compatible", lambda _: False)
        with pytest.raises(RuntimeError):
            launch_workbench.choose_port(port)
        monkeypatch.setattr(launch_workbench, "compatible", lambda _: True)
        assert launch_workbench.choose_port(port) == (port, True)
