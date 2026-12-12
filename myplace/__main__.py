"""Start MyPlace on loopback by default."""

import argparse
import os
from pathlib import Path

import uvicorn


def main():
    parser = argparse.ArgumentParser(description="Run the MyPlace local dashboard")
    parser.add_argument("--host", default="127.0.0.1", help="Listen address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Listen port (default: 8000)")
    parser.add_argument("--state-dir", type=Path, help="Override MYPLACE_DATA_DIR for this run")
    args = parser.parse_args()
    if args.state_dir is not None:
        os.environ["MYPLACE_DATA_DIR"] = str(args.state_dir.expanduser().absolute())
    uvicorn.run("myplace.app:app", host=args.host, port=args.port, proxy_headers=False,
                server_header=False)


if __name__ == "__main__":
    main()
