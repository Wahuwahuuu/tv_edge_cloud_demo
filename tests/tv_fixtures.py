"""Deterministic HTTP replies for tests of the app control path."""
import json
from unittest.mock import Mock


def completion(plan):
    return {"choices": [{"message": {"content": json.dumps(plan, ensure_ascii=False)}}]}


def app_client(model):
    client = Mock(model=model)

    def send(path, payload):
        spec = payload["response_format"]["json_schema"]
        if spec["name"] == "choice":
            return completion({"类别": "其他"} if "类别" in spec["schema"]["properties"] else {"意图": "控制"})
        messages = payload["messages"]
        observation, query = messages[-1]["content"].split("\n用户：", 1)
        return completion(client.control(query, observation, messages[1:-1])["plan"])

    client._request.side_effect = send
    return client
