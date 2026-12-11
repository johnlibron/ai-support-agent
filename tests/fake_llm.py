import json
from types import SimpleNamespace


def tool_call(id_, name, **arguments):
    return SimpleNamespace(id=id_, function=SimpleNamespace(name=name, arguments=json.dumps(arguments)))


def completion(content=None, calls=None):
    message = SimpleNamespace(content=content, tool_calls=calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class ScriptedOpenAI:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.requests.append(json.loads(json.dumps(kwargs, default=str)))
        return self.responses.pop(0)


FINAL = """Here is what I found.
```json
{"summary": "Checkout fails when a discount is missing.",
 "root_cause": "total() reads discount.amount without a None check.",
 "confidence": "high", "evidence": [{"path": "app/checkout.py", "line": 3, "note": "dereferences discount"}],
 "fix": {"summary": "Treat a missing discount as zero.", "files": ["app/checkout.py"]},
 "workaround": "Turn off the discount banner so carts never get a null discount."}
```"""
