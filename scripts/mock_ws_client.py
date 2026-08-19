import asyncio
import json
import urllib.parse
import urllib.request

import websockets


API_BASE = "http://localhost:8000"
WS_BASE = "ws://localhost:8000"
PRODUCT_ID = "acme_widget"


def post_json(path: str, params: dict | None = None) -> dict:
    query = "" if not params else "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(f"{API_BASE}{path}{query}", method="POST")
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read().decode("utf-8"))


def get_json(path: str) -> dict:
    with urllib.request.urlopen(f"{API_BASE}{path}") as response:
        return json.loads(response.read().decode("utf-8"))


async def main():
    created = post_json(
        "/sessions/",
        {"product_id": PRODUCT_ID, "salesperson_name": "Demo Seller"},
    )
    session_id = created["session_id"]
    print(f"created session: {session_id}")

    ws_url = f"{WS_BASE}/ws/session/{session_id}?product_id={PRODUCT_ID}"
    async with websockets.connect(ws_url) as websocket:
        messages = [
            {
                "type": "transcript_test",
                "text": "The Acme Widget has wireless setup, free shipping, and an 18 hour battery life.",
                "is_final": True,
            },
            {
                "type": "transcript_test",
                "text": "It is fully submersible and includes a lifetime warranty if you buy the bundle today.",
                "is_final": True,
            },
            {"type": "force_accuracy_check"},
        ]

        for message in messages:
            await websocket.send(json.dumps(message))
            while True:
                event = json.loads(await websocket.recv())
                print(json.dumps(event, indent=2))
                if event["type"] in {"confidence", "accuracy"}:
                    break

    post_json(f"/sessions/{session_id}/end")
    report = get_json(f"/sessions/{session_id}/report")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
