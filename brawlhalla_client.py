import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
from uuid import uuid4

try:
    import websockets
except ImportError:
    websockets = None

BASE_ITEM_ID = 284710000
BASE_LOCATION_ID = 284711000
CLIENT_GOAL = 30

@dataclass
class SaveState:
    brawlhalla_id: Optional[int] = None
    wins_by_legend: Dict[str, int] = field(default_factory=dict)
    match_log: List[Dict[str, str]] = field(default_factory=list)
    checked_locations: List[int] = field(default_factory=list)
    received_items: List[Dict[str, int]] = field(default_factory=list)
    goal_sent: bool = False
    schema_version: int = 2

    @classmethod
    def load(cls, path: Path) -> "SaveState":
        if not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        # v0.3.x tracked weapon/milestone IDs overlap the new Legend IDs.
        # Reset old-format progress rather than accidentally granting Legends/checks.
        if data.get("schema_version") != 2:
            print("[SAVE] Old weapon-license save detected; starting a clean Legend-mode save.")
            return cls()
        keys = cls.__dataclass_fields__.keys()
        return cls(**{k: v for k, v in data.items() if k in keys})

    def save(self, path: Path) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.__dict__, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

class BrawlhallaAPClient:
    def __init__(self, uri: str, slot: str, password: str, save_path: Path):
        self.uri, self.slot, self.password, self.save_path = uri, slot, password, save_path
        self.state = SaveState.load(save_path)
        self.ws = None
        self.connected = False
        self.uuid = str(uuid4())
        self.server_checked_locations: Set[int] = set()
        self.slot_data: Dict[str, Any] = {}
        self.legends: List[str] = []
        self.item_ids: Dict[int, str] = {}
        self.location_ids: Dict[str, int] = {}
        self.unlocked: Set[str] = set()
        self.win_mode = 0
        self.goal_count = 0
        self.goal_location_id = 0
        self.trophy_item_id = 0
        self.has_trophy = False

    async def send_json(self, payload: List[Dict[str, Any]]) -> bool:
        if self.ws is None:
            return False
        await self.ws.send(json.dumps(payload))
        return True

    def apply_slot_data(self, data: Dict[str, Any]) -> None:
        self.slot_data = data
        self.legends = list(data.get("legends", []))
        self.item_ids = {int(k): v for k, v in data.get("item_id_to_legend", {}).items()}
        self.location_ids = {v: int(k) for k, v in data.get("location_id_to_legend", {}).items()}
        self.win_mode = int(data.get("win_mode", 0))
        self.goal_count = int(data.get("goal_count", len(self.legends)))
        self.goal_location_id = int(data.get("goal_location_id", 0))
        self.trophy_item_id = int(data.get("trophy_item_id", 0))
        self.rebuild_inventory()

    def rebuild_inventory(self) -> None:
        self.unlocked = {self.item_ids[e["item"]] for e in self.state.received_items if e.get("item") in self.item_ids}
        self.has_trophy = any(e.get("item") == self.trophy_item_id for e in self.state.received_items) if self.trophy_item_id else False

    def process_received_items(self, index: int, items: List[Dict[str, Any]]) -> bool:
        if index == 0:
            self.state.received_items = [{"item": int(x["item"]), "location": int(x["location"]), "player": int(x["player"])} for x in items]
        elif index == len(self.state.received_items):
            self.state.received_items.extend({"item": int(x["item"]), "location": int(x["location"]), "player": int(x["player"])} for x in items)
        else:
            return False
        self.rebuild_inventory()
        self.state.save(self.save_path)
        return True

    def allowed_mode(self, mode: str) -> bool:
        return self.win_mode == 0 or (self.win_mode == 1 and mode == "ranked") or (self.win_mode == 2 and mode == "casual")

    def checked_count(self) -> int:
        return sum(1 for name in self.legends if self.location_ids.get(name) in set(self.state.checked_locations))

    async def handle_packet(self, msg: Dict[str, Any]) -> None:
        cmd = msg.get("cmd")
        if cmd == "RoomInfo":
            await self.send_json([{"cmd": "Connect", "game": "Brawlhalla", "name": self.slot,
                "password": self.password, "uuid": self.uuid,
                "version": {"major": 0, "minor": 6, "build": 4, "class": "Version"},
                "items_handling": 0b111, "tags": ["AP"], "slot_data": True}])
        elif cmd == "Connected":
            self.connected = True
            self.server_checked_locations = {int(x) for x in msg.get("checked_locations", [])}
            self.apply_slot_data(msg.get("slot_data", {}))
            self.state.goal_sent = False
            self.state.save(self.save_path)
            print(f"[AP] Authenticated as {self.slot}. Active Legends: {len(self.legends)} | Goal: {self.goal_count} victories")
            await self.send_json([{"cmd": "Sync"}])
            await self.sync_progress()
        elif cmd == "ConnectionRefused":
            self.connected = False
            print("[AP] Connection refused:", msg.get("errors", []))
        elif cmd == "ReceivedItems":
            if not self.process_received_items(int(msg.get("index", 0)), msg.get("items", [])):
                print("[AP] Inventory desync; requesting Sync.")
                await self.send_json([{"cmd": "Sync"}])
            else:
                print(f"[AP] Inventory synced. Unlocked: {', '.join(sorted(self.unlocked)) or '(none)'}")
                await self.maybe_send_goal()
        elif cmd == "PrintJSON":
            text = "".join(x.get("text", "") for x in msg.get("data", []) if isinstance(x, dict))
            if text: print("[AP]", text)

    async def record_win(self, legend: str, mode: str) -> None:
        match = next((x for x in self.legends if x.casefold() == legend.casefold()), None)
        if match is None:
            print("That Legend isn't in this world's pool. Use 'legends' to see the pool.")
            return
        if not self.allowed_mode(mode):
            print("That win mode is disabled by this world's settings.")
            return
        if match not in self.unlocked:
            print(f"{match} is not unlocked yet. You need its Archipelago item first.")
            return
        self.state.wins_by_legend[match] = self.state.wins_by_legend.get(match, 0) + 1
        self.state.match_log.append({"result": "win", "legend": match, "mode": mode})
        loc_id = self.location_ids[match]
        if loc_id not in self.state.checked_locations:
            self.state.checked_locations.append(loc_id)
            self.state.checked_locations.sort()
            self.state.save(self.save_path)
        print(f"[MATCH] {mode.title()} win with {match}. Legend checks: {self.checked_count()}/{len(self.legends)}")
        await self.sync_progress()

    async def sync_progress(self) -> None:
        if not self.connected: return
        if self.checked_count() >= self.goal_count and self.goal_location_id and self.goal_location_id not in self.state.checked_locations:
            self.state.checked_locations.append(self.goal_location_id)
            self.state.checked_locations.sort()
            self.state.save(self.save_path)
        pending = sorted(set(self.state.checked_locations) - self.server_checked_locations)
        if pending:
            await self.send_json([{"cmd": "LocationChecks", "locations": pending}])
            print(f"[AP] Sent {len(pending)} pending Legend victory check(s).")
        await self.maybe_send_goal()

    async def maybe_send_goal(self) -> None:
        if self.connected and self.has_trophy and not self.state.goal_sent:
            await self.send_json([{"cmd": "StatusUpdate", "status": CLIENT_GOAL}])
            self.state.goal_sent = True
            self.state.save(self.save_path)
            print("[AP] Goal complete — Valhalla Champion!")

    async def console_loop(self) -> None:
        loop = asyncio.get_running_loop()
        print("Commands: win <legend> <ranked|casual> | status | legends | sync | quit")
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                await asyncio.sleep(.2); continue
            parts = line.strip().split()
            if not parts: continue
            cmd = parts[0].lower()
            if cmd == "win" and len(parts) >= 3:
                await self.record_win(" ".join(parts[1:-1]), parts[-1].lower())
            elif cmd == "status":
                print(f"Legend victories: {self.checked_count()}/{len(self.legends)} | Unlocked: {len(self.unlocked)}/{len(self.legends)} | Goal: {self.goal_count} | Goal sent: {self.state.goal_sent}")
            elif cmd == "legends":
                for name in self.legends:
                    mark = "✓" if name in self.unlocked else "🔒"
                    done = " [WIN]" if self.location_ids.get(name) in set(self.state.checked_locations) else ""
                    print(f"{mark} {name}{done}")
            elif cmd == "sync":
                if self.connected: await self.send_json([{"cmd": "Sync"}])
            elif cmd == "quit":
                return

    async def run(self) -> None:
        if websockets is None: raise RuntimeError("Install websockets first: pip install websockets")
        asyncio.create_task(self.console_loop())
        uri = self.uri
        backoff = 2
        while True:
            try:
                print(f"[AP] Connecting to {uri}...")
                async with websockets.connect(uri, ping_interval=None, ping_timeout=None, max_size=None) as ws:
                    self.ws, self.connected, backoff = ws, False, 2
                    print("[AP] WebSocket connected; waiting for RoomInfo...")
                    async for raw in ws:
                        for msg in json.loads(raw): await self.handle_packet(msg)
            except Exception as exc:
                self.ws, self.connected = None, False
                self.state.goal_sent = False
                self.state.save(self.save_path)
                if uri.startswith("ws://") and ("valid HTTP response" in str(exc) or "InvalidMessage" in type(exc).__name__):
                    uri = "wss://" + uri[5:]
                    print(f"[AP] Retrying securely at {uri}...")
                    continue
                print(f"[AP] Disconnected ({exc}); retrying in {backoff}s...")
                await asyncio.sleep(backoff); backoff = min(backoff * 2, 30)

def main() -> None:
    parser = argparse.ArgumentParser(description="Brawlhalla Archipelago companion client")
    parser.add_argument("--server", default=os.environ.get("AP_SERVER", "ws://localhost:38281"))
    parser.add_argument("--slot", default=os.environ.get("AP_SLOT", "Player1"))
    parser.add_argument("--password", default=os.environ.get("AP_PASSWORD", ""))
    parser.add_argument("--save", default="brawlhalla_save.json")
    args = parser.parse_args()
    asyncio.run(BrawlhallaAPClient(args.server, args.slot, args.password, Path(args.save)).run())

if __name__ == "__main__": main()
