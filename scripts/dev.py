"""No-Docker local stack: real Postgres 16 + API + MCP server + dev IdP.

    python scripts/dev.py            # start everything (Ctrl+C stops all)
    python scripts/dev.py pg         # only Postgres on 5504 (+ migrate/seed)
    python scripts/dev.py stop-pg    # stop Postgres
    python scripts/dev.py reset      # stop Postgres and delete .data/pg (fresh demo data next start)

Postgres binaries come from the `pgserver` wheel (no system install, no Docker). Data lives
in .data/pg. The web app is started separately: `cd web && npm run dev`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / ".data" / "pg"
PORT = int(os.getenv("PG_PORT", "5504"))
LOG = ROOT / ".data" / "logs"


def pg_bin(name: str) -> str:
    import pgserver

    exe = name + (".exe" if os.name == "nt" else "")
    return str(Path(pgserver.__file__).parent / "pginstall" / "bin" / exe)


def pg_running() -> bool:
    return (
        subprocess.run(
            [pg_bin("pg_isready"), "-h", "127.0.0.1", "-p", str(PORT)], capture_output=True
        ).returncode
        == 0
    )


def start_pg() -> None:
    LOG.mkdir(parents=True, exist_ok=True)
    if not (DATA / "PG_VERSION").exists():
        DATA.mkdir(parents=True, exist_ok=True)
        pw = ROOT / ".data" / "pgpass.tmp"
        pw.write_text("postgres")
        subprocess.run(
            [
                pg_bin("initdb"),
                "-D",
                str(DATA),
                "-U",
                "postgres",
                "--auth=scram-sha-256",
                f"--pwfile={pw}",
                "-E",
                "UTF8",
            ],
            check=True,
            capture_output=True,
        )
        pw.unlink()
    if not pg_running():
        subprocess.run(
            [
                pg_bin("pg_ctl"),
                "-D",
                str(DATA),
                "-l",
                str(LOG / "postgres.log"),
                "-o",
                f"-p {PORT} -c listen_addresses=127.0.0.1",
                "-w",
                "start",
            ],
            check=True,
            # Don't let the server inherit our stdout: on Windows that keeps pipes open forever.
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    os.environ.setdefault(
        "DATABASE_ADMIN_URL", f"postgresql://postgres:postgres@127.0.0.1:{PORT}/supportpilot"
    )
    os.environ.setdefault(
        "DATABASE_URL", f"postgresql://supportpilot_app:supportpilot_app_dev@127.0.0.1:{PORT}/supportpilot"
    )
    from supportpilot.migrate import migrate, seed

    migrate()
    seed()
    print(f"postgres ready on 127.0.0.1:{PORT} (migrated + seeded)")


def stop_pg() -> None:
    subprocess.run([pg_bin("pg_ctl"), "-D", str(DATA), "-m", "fast", "stop"])


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd == "stop-pg":
        return stop_pg()
    if cmd == "reset":
        if pg_running():
            stop_pg()
        shutil.rmtree(DATA, ignore_errors=True)
        print(f"deleted {DATA.relative_to(ROOT)}; the next start creates and seeds a fresh database")
        return
    start_pg()
    if cmd == "pg":
        return
    py = sys.executable
    # Same demo token as .env.example and scripts/mcp_smoke.py, so local MCP also needs a bearer token.
    env = {"MCP_BEARER_TOKEN": "dev-mcp-token", **os.environ, "PYTHONUNBUFFERED": "1"}
    procs = {
        "devidp": [py, "-m", "uvicorn", "devidp.app:app", "--host", "127.0.0.1", "--port", "8304"],
        "api": [py, "-m", "uvicorn", "supportpilot.api:app", "--host", "127.0.0.1", "--port", "8104"],
        "mcp": [py, "-m", "supportpilot.mcp_server"],
    }
    running = {}
    for name, args in procs.items():
        f = open(LOG / f"{name}.log", "a", buffering=1)
        running[name] = (
            subprocess.Popen(args, cwd=ROOT / "backend", env=env, stdout=f, stderr=subprocess.STDOUT),
            f,
        )
        print(f"started {name} (log: .data/logs/{name}.log)")
    print(
        "API http://localhost:8104  MCP http://localhost:8204/mcp  IdP http://localhost:8304  — Ctrl+C to stop"
    )
    try:
        while True:
            for name, (p, _) in running.items():
                if p.poll() is not None:
                    raise SystemExit(f"{name} exited with {p.returncode}; see .data/logs/{name}.log")
            time.sleep(1)
    except (KeyboardInterrupt, SystemExit) as e:
        for p, f in running.values():
            p.terminate()
            f.close()
        if isinstance(e, SystemExit):
            raise


if __name__ == "__main__":
    main()
