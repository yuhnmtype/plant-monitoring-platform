"""Start the read API on 127.0.0.1:8000: python -m plantmon.api (from the repo root)."""

import sys

import uvicorn

from plantmon.api.app import HOST, PORT, Refused, create_app


def main() -> int:
    try:
        app = create_app()
    except Refused as reason:
        print(f"Refused: {reason}")
        return 1
    uvicorn.run(app, host=HOST, port=PORT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
