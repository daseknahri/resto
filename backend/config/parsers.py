"""Object-only JSON body parser (heavy31-D).

Every API door in this codebase reads fields off a JSON object
(``request.data.get(...)``); no endpoint accepts a top-level list /
string / number body. Before this parser, a non-object JSON body
crashed ``.get`` with AttributeError -- a 500 -- on every accounts /
menu door that lacked an explicit isinstance guard (next38/39 fixed
the sales doors one by one; the remaining doors are covered here,
once, at the parser boundary). A non-object body is now a clean
400 ParseError before any handler, lookup, or mutation runs.

Bodyless POSTs still reach handlers as {} (DRF Request layer).
Form/multipart bodies are unaffected (their parsers always produce
a QueryDict). Webhooks that read the raw body for signature
verification never touch ``request.data``, so they are unaffected.
"""
from rest_framework.exceptions import ParseError
from rest_framework.parsers import JSONParser


class ObjectJSONParser(JSONParser):
    """JSONParser that only accepts a top-level JSON object."""

    def parse(self, stream, media_type=None, parser_context=None):
        data = super().parse(stream, media_type, parser_context)
        if not isinstance(data, dict):
            raise ParseError(
                {"detail": "Request body must be a JSON object.",
                 "code": "invalid_body"})
        return data
