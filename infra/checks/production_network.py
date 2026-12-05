"""Check that in the production profile only the gateway can reach outside the docker network.

    docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile ml --profile llm \
        config --format json | python infra/checks/production_network.py

Every other service must be only on internal networks, so it cannot send data anywhere (Q1).
"""

import json
import sys

OPEN_TO = {"gateway"}


def services_with_a_way_out(config: dict) -> list[str]:
    networks = config.get("networks", {})
    found = []
    for name, service in config["services"].items():
        if service.get("network_mode") == "host":
            found.append(name)
            continue
        on = service.get("networks") or {"default": None}
        if any(not networks.get(net, {}).get("internal", False) for net in on):
            found.append(name)
    return sorted(found)


def main() -> int:
    config = json.load(sys.stdin)
    unexpected = [name for name in services_with_a_way_out(config) if name not in OPEN_TO]
    missing = sorted(OPEN_TO - set(config["services"]))
    if unexpected or missing:
        if unexpected:
            print(f"Not on internal networks only: {', '.join(unexpected)}")
        if missing:
            print(f"Missing from the configuration: {', '.join(missing)}")
        return 1
    print(f"Only {', '.join(sorted(OPEN_TO))} can reach outside the docker network.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
