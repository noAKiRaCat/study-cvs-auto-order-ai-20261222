import argparse
import json
from datetime import date

from .config import Settings
from .features import DataError
from .model import train


def main():
    parser = argparse.ArgumentParser(description="Train and evaluate a T+1 sales model")
    parser.add_argument("--as-of-date", type=date.fromisoformat)
    parser.add_argument("--validation-days", type=int, default=28)
    args = parser.parse_args()
    settings = Settings.load()
    print(f"Source: {settings.source} {settings.sales}", flush=True)
    try:
        result = train(settings, args.as_of_date, args.validation_days)
    except DataError as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    print(f"Artifacts: {settings.artifacts}")


if __name__ == "__main__":
    main()
