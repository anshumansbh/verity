"""verity — chat with your Verity server from the terminal.

verity login --server https://verity.example.com --email you@example.com
verity chat                      # interactive; Ctrl-C cancels the current answer
verity chat --last "and tomorrow?"
verity approvals [approve|deny <id>]
verity conversations | verity show <id> | verity usage | verity logout
"""

import argparse
import getpass
import socket
import sys
from collections.abc import Callable, Sequence
from contextlib import closing
from typing import Any, TextIO

import httpx

from verity_cli.client import ApiError, VerityClient
from verity_cli.config import ClientConfig

ClientFactory = Callable[[str, str | None], VerityClient]
TERMINAL = {"run.completed", "run.failed", "run.cancelled"}


def _default_factory(server: str, token: str | None) -> VerityClient:
    return VerityClient(server, token)


class Cli:
    def __init__(self, out: TextIO, stdin: TextIO, factory: ClientFactory) -> None:
        self.out, self.stdin, self.factory = out, stdin, factory
        self.config = ClientConfig.load()

    def print(self, *args: Any, end: str = "\n") -> None:
        print(*args, file=self.out, end=end, flush=True)

    def client(self) -> VerityClient:
        if not self.config.token:
            raise ApiError(401, "unauthenticated", "Not logged in. Run: verity login")
        return self.factory(self.config.server, self.config.token)

    # ------------------------------------------------------------------ account
    def login(self, args: argparse.Namespace) -> int:
        server = (args.server or self.config.server).rstrip("/")
        email = args.email or self.config.email or input("Email: ")
        password = (
            self.stdin.readline().rstrip("\n")
            if args.password_stdin
            else getpass.getpass("Password: ")
        )
        client = self.factory(server, None)
        try:
            body = client.request(
                "POST",
                "/v1/auth/login",
                json={
                    "email": email,
                    "password": password,
                    "device_name": args.device_name or f"cli@{socket.gethostname()}"[:100],
                    "device_kind": "cli",
                },
            )
        finally:
            client.close()
        self.config = ClientConfig(
            server=server, token=body["token"], device_id=body["device"]["id"], email=email
        )
        self.config.save()
        self.print(
            f"Logged in to {server} as {body['user']['email']}. "
            "This device stays signed in until you run: verity logout"
        )
        return 0

    def logout(self, _args: argparse.Namespace) -> int:
        if self.config.token:
            client = self.client()
            try:
                client.request("POST", "/v1/auth/logout")
            except ApiError as exc:
                if exc.status != 401:
                    raise
            finally:
                client.close()
        self.config = ClientConfig(server=self.config.server, email=self.config.email)
        self.config.save()
        self.print("Logged out; this device's token is revoked.")
        return 0

    def whoami(self, _args: argparse.Namespace) -> int:
        with closing(self.client()) as client:
            me = client.request("GET", "/v1/me")
        self.print(f"{me['display_name']} <{me['email']}> on {self.config.server}")
        return 0

    # ------------------------------------------------------------------ conversations
    def conversations(self, args: argparse.Namespace) -> int:
        with closing(self.client()) as client:
            items = client.request(
                "GET",
                "/v1/conversations",
                params={"include_archived": args.all, "limit": args.limit},
            )["items"]
        for c in items:
            self.print(
                f"{c['id']}  {c['updated_at'][:16].replace('T', ' ')}  {c['title'] or '(untitled)'}"
            )
        if not items:
            self.print("No conversations yet. Start one with: verity chat")
        return 0

    def show(self, args: argparse.Namespace) -> int:
        with closing(self.client()) as client:
            items = client.request(
                "GET",
                f"/v1/conversations/{args.conversation_id}/messages",
                params={"limit": args.limit},
            )["items"]
        for m in items:
            text = "".join(p["text"] for p in m["parts"])
            label = "you" if m["role"] == "user" else "verity"
            suffix = f"  [{m['stop_reason']}]" if m["stop_reason"] in ("cancelled", "error") else ""
            self.print(f"{label}> {text}{suffix}\n")
        return 0

    def usage(self, args: argparse.Namespace) -> int:
        with closing(self.client()) as client:
            body = client.request("GET", "/v1/usage", params={"days": args.days})
        self.print(
            f"Today ${body['today_cost_usd']} of ${body['daily_limit_usd']}; "
            f"last {args.days} days ${body['total_cost_usd']}"
        )
        for line in body["lines"]:
            self.print(
                f"  {line['day']}  {line['model']:<20} {line['purpose']:<16} "
                f"calls={line['calls']} ${line['cost_usd']}"
            )
        return 0

    # ------------------------------------------------------------------ chat
    def chat(self, args: argparse.Namespace) -> int:
        with closing(self.client()) as client:
            conversation_id = self._pick_conversation(client, args)
            if args.message:
                return self._turn(client, conversation_id, " ".join(args.message), args.profile)
            self.print(
                "Chatting with Verity. Ctrl-C cancels an answer, Ctrl-D or /quit exits, "
                "/new starts a new conversation."
            )
            while True:
                self.print("you> ", end="")
                line = self.stdin.readline()
                if not line:
                    self.print("")
                    return 0
                text = line.strip()
                if text in ("/quit", "/exit"):
                    return 0
                if text == "/new":
                    conversation_id = self._new_conversation(client)
                    self.print("(new conversation)")
                    continue
                if text:
                    self._turn(client, conversation_id, text, args.profile)

    def _pick_conversation(self, client: VerityClient, args: argparse.Namespace) -> str:
        if args.conversation:
            return str(args.conversation)
        if args.last:
            items = client.request("GET", "/v1/conversations", params={"limit": 1})["items"]
            if items:
                return str(items[0]["id"])
        return self._new_conversation(client)

    def _new_conversation(self, client: VerityClient) -> str:
        return str(client.request("POST", "/v1/conversations", json={"channel": "cli"})["id"])

    def _turn(
        self, client: VerityClient, conversation_id: str, text: str, profile: str | None
    ) -> int:
        body = client.request(
            "POST",
            f"/v1/conversations/{conversation_id}/messages",
            json={"parts": [{"type": "text", "text": text}], "options": {"model_profile": profile}},
        )
        run_id = body["run"]["id"]
        self.print("verity> ", end="")
        cursor = 0
        cancelled = False
        reconnects = 0
        while True:
            try:
                for event in client.events(run_id, after=cursor):
                    cursor = event.id or cursor
                    if event.type == "message.delta":
                        self.print(event.data["text"], end="")
                    elif event.type == "tool.started":
                        self.print(f"\n  [tool] {event.data.get('summary', event.data['tool'])}")
                    elif event.type == "approval.requested":
                        if not self._ask_approval(client, event.data):
                            self.print("  [left pending — decide later with: verity approvals]")
                            return 0
                    elif event.type in TERMINAL:
                        return self._finish(event.type, event.data, cancelled)
                return 0  # stream closed without a terminal event (server shutting down)
            except KeyboardInterrupt:
                if cancelled:
                    raise
                cancelled = True
                client.request("POST", f"/v1/runs/{run_id}/cancel")
            except httpx.TransportError:
                reconnects += 1
                if reconnects > 3:
                    self.print(
                        "\n[connection lost; the answer continues on the server — "
                        "see it with: verity show " + conversation_id + "]"
                    )
                    return 1

    def _ask_approval(self, client: VerityClient, data: dict[str, Any]) -> bool:
        """Prompt for a decision. False if there was no answer (left pending)."""
        self.print(f"\n  Approval needed ({data.get('risk')}, {data.get('reason')}):")
        self.print(f"    {data.get('summary')}")
        self.print("  Allow? [y]es / [n]o / [a]lways for this tool: ", end="")
        answer = self.stdin.readline().strip().lower()
        if answer not in ("y", "yes", "n", "no", "a", "always"):
            return False
        client.request(
            "POST",
            f"/v1/approvals/{data['approval_id']}/decision",
            json={"approve": answer[0] in "ya", "remember": answer[0] == "a"},
        )
        self.print("verity> ", end="")
        return True

    def approvals(self, args: argparse.Namespace) -> int:
        with closing(self.client()) as client:
            if args.action == "list":
                items = client.request("GET", "/v1/approvals")["items"]
                for a in items:
                    self.print(f"{a['id']}  {a['risk']:<22} {a['summary']}")
                if not items:
                    self.print("No pending approvals.")
                return 0
            if not args.approval_id:
                self.print("Give the approval id (see: verity approvals).")
                return 2
            result = client.request(
                "POST",
                f"/v1/approvals/{args.approval_id}/decision",
                json={"approve": args.action == "approve", "remember": args.remember},
            )
            self.print(f"{result['status']}: {result['summary']}")
            return 0

    def _finish(self, event_type: str, data: dict[str, Any], cancelled: bool) -> int:
        if event_type == "run.completed":
            usage = data.get("usage", {})
            self.print(
                f"\n  ({usage.get('model', '?')}, {usage.get('input_tokens', 0)}→"
                f"{usage.get('output_tokens', 0)} tokens, ${usage.get('cost_usd', '0')})\n"
            )
            return 0
        if event_type == "run.cancelled" or cancelled:
            self.print("\n  [cancelled]\n")
            return 130
        error = data.get("error", {})
        self.print(f"\n  [failed: {error.get('detail', 'unknown error')}]\n")
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verity", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("login", help="Sign this device in (once; stays signed in)")
    p.add_argument("--server")
    p.add_argument("--email")
    p.add_argument("--device-name")
    p.add_argument("--password-stdin", action="store_true")
    sub.add_parser("logout", help="Revoke this device's token")
    sub.add_parser("whoami")

    p = sub.add_parser("chat", help="Chat (interactive without a message)")
    group = p.add_mutually_exclusive_group()
    group.add_argument("-c", "--conversation", help="Conversation id to continue")
    group.add_argument("-l", "--last", action="store_true", help="Continue the latest one")
    p.add_argument("-p", "--profile", help="Model profile: fast, balanced, deep")
    p.add_argument("message", nargs="*")

    p = sub.add_parser("conversations", help="List conversations")
    p.add_argument("--all", action="store_true", help="Include archived")
    p.add_argument("--limit", type=int, default=20)
    p = sub.add_parser("show", help="Print a conversation")
    p.add_argument("conversation_id")
    p.add_argument("--limit", type=int, default=50)
    p = sub.add_parser("approvals", help="List or decide pending approvals")
    p.add_argument("action", nargs="?", choices=["list", "approve", "deny"], default="list")
    p.add_argument("approval_id", nargs="?")
    p.add_argument("--remember", action="store_true", help="Also allow this tool for 30 days")
    p = sub.add_parser("usage", help="Model spend")
    p.add_argument("--days", type=int, default=7)
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    out: TextIO = sys.stdout,
    stdin: TextIO = sys.stdin,
    factory: ClientFactory = _default_factory,
) -> int:
    args = build_parser().parse_args(argv)
    cli = Cli(out, stdin, factory)
    handler = getattr(cli, args.command)
    try:
        return int(handler(args))
    except ApiError as exc:
        needs_hint = exc.status == 401 and args.command != "login"
        hint = " Run: verity login" if needs_hint and "verity login" not in exc.detail else ""
        print(f"Error: {exc.detail}{hint}", file=sys.stderr)
        return 1
    except httpx.TransportError as exc:
        print(f"Error: can't reach {cli.config.server} ({type(exc).__name__}).", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except EOFError:
        print(
            "Error: no input (run this in an interactive terminal, or use --password-stdin).",
            file=sys.stderr,
        )
        return 1


def run() -> None:
    raise SystemExit(main())
