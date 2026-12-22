"""What goes on the queue. The worker checks every message again, because a queue can hold anything."""

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, uuid4

COLOURS = 16


class BadMessage(Exception):
    """The message can never be processed. After enough tries SQS moves it to the dead letter queue."""


@dataclass(frozen=True)
class Click:
    id: str
    x: int
    y: int
    colour: int
    clicked_at: datetime


def new_click(x, y, colour):
    return Click(str(uuid4()), x, y, colour, datetime.now(timezone.utc))


def click_to_json(click):
    return json.dumps({
        "type": "click",
        "id": click.id,
        "x": click.x,
        "y": click.y,
        "colour": click.colour,
        "clicked_at": click.clicked_at.isoformat(),
    })


def broken_message(message_id):
    return json.dumps({"type": "broken", "id": message_id})


def whole(data, name, limit):
    value = data.get(name)
    if type(value) is not int or not 0 <= value < limit:
        raise BadMessage(f"{name} must be a whole number from 0 to {limit - 1}")
    return value


def parse_click(body, canvas_size):
    try:
        data = json.loads(body)
    except ValueError:
        raise BadMessage("The message is not valid JSON") from None
    if not isinstance(data, dict):
        raise BadMessage("The message is not a JSON object")
    if data.get("type") != "click":
        raise BadMessage("The message is not a click")
    try:
        click_id = str(UUID(data["id"]))
        clicked_at = datetime.fromisoformat(data["clicked_at"])
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BadMessage("The message has no valid id or clicked_at") from None
    if clicked_at.tzinfo is None:
        raise BadMessage("clicked_at has no time zone")
    return Click(
        click_id,
        whole(data, "x", canvas_size),
        whole(data, "y", canvas_size),
        whole(data, "colour", COLOURS),
        clicked_at,
    )
