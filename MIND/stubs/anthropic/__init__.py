"""
Stub for the anthropic package — used in testing environments without the real package.

Provides Anthropic class with a create() method that returns configurable mock responses.
Tests use unittest.mock to override the return values at the test level.
"""


class _TextContent:
    def __init__(self, text: str):
        self.text = text


class _Message:
    def __init__(self, text: str = "[]"):
        self.content = [_TextContent(text)]


class _Messages:
    def create(self, *args, **kwargs) -> _Message:
        return _Message("[]")


class Anthropic:
    def __init__(self, api_key: str = "", **kwargs):
        self.api_key = api_key
        self.messages = _Messages()
