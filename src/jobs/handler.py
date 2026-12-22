import json


def handler(event, context):
    http = event["requestContext"]["http"]
    if (http["method"], http["path"]) == ("GET", "/health"):
        return _json(200, {"status": "ok"})
    return _json(404, {"error": "not found"})


def _json(status, body):
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(body),
    }
