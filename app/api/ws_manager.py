import json
from typing import Dict, Set

from fastapi import WebSocket


class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[int, Set[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, telegram_id: int):
        await websocket.accept()
        if telegram_id not in self.active_connections:
            self.active_connections[telegram_id] = set()
        self.active_connections[telegram_id].add(websocket)

    def disconnect(self, websocket: WebSocket, telegram_id: int):
        if telegram_id in self.active_connections:
            self.active_connections[telegram_id].discard(websocket)
            if not self.active_connections[telegram_id]:
                del self.active_connections[telegram_id]

    async def send_to_chat(self, telegram_id: int, data: dict):
        connections = self.active_connections.get(telegram_id, set())
        dead = []
        for ws in connections:
            try:
                await ws.send_text(json.dumps(data))
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws, telegram_id)

    async def broadcast_new_message(self, telegram_id: int, data: dict):
        """Broadcast to all open chat windows for this user + the user list."""
        await self.send_to_chat(telegram_id, data)
        await self.send_to_chat(0, data)  # 0 = global listener for user list


manager = ConnectionManager()
