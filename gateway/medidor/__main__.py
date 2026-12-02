import argparse
import asyncio
import logging

from .app import serve


def main() -> None:
    parser = argparse.ArgumentParser(description="Gateway do medidor T161 (RS485 -> servidor dos carregadores)")
    parser.add_argument("--config", default="config.json", help="arquivo de configuracao (criado se nao existir)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        asyncio.run(serve(args.config))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
