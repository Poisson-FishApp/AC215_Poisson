"""Builders shared by the tests: fake HTTP responses, PDFs, web pages and Gemini responses."""

import random

import pymupdf
import requests
from google.genai import types


def make_response(url, content=b"", status=200, content_type="text/html", final_url=None, headers=None):
    response = requests.Response()
    response.status_code = status
    response._content = content
    response.headers["Content-Type"] = content_type
    response.headers.update(headers or {})
    response.url = final_url or url
    return response


def make_pdf(title):
    # Each page needs a body of text: inspect drops header/footer-like text, which on a
    # page with a single line is all of it
    body = "\n".join(f"Rule {i}: the daily limit for trout is five fish in all public waters." for i in range(20))
    with pymupdf.open() as pdf:
        for heading in (title, "Page two"):
            pdf.new_page().insert_textbox(pymupdf.Rect(72, 150, 540, 700), f"{heading}\n\n{body}")
        return pdf.tobytes()


def article_page(heading, sentence, repeat=20):
    """An HTML page with enough article text for trafilatura to extract."""
    paragraphs = "".join(f"<p>{sentence} (rule {i})</p>" for i in range(repeat))
    return f"<html><body><article><h1>{heading}</h1>{paragraphs}</article></body></html>".encode()


WORDS = (
    "trout bass walleye salmon limit daily possession inches minimum season open closed lake river "
    "stream tributary hook bait artificial lure gear net license angler county region special water "
    "catch release harvest creel length slot spawning hatchery shoreline boat ice winter"
).split()


def regulation_text(seed, words=400):
    """Made-up regulation prose for the 2026 season; different seeds share almost no 8-word phrases."""
    rng = random.Random(seed)
    return "Regulations for the 2026 season. " + " ".join(rng.choice(WORDS) for _ in range(words))


def regulation_page(seed, heading="Fishing Regulations", edit=""):
    """An HTML page of regulation_text; edit appends text, for a lightly changed later edition."""
    return (
        f"<html><body><article><h1>{heading}</h1><p>{regulation_text(seed)}{edit}</p></article></body></html>".encode()
    )


def function_call_turn(*calls):
    """A model turn calling tools: each call is (name, args)."""
    parts = [types.Part.from_function_call(name=name, args=args) for name, args in calls]
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=parts))])


def text_turn(text):
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part.from_text(text=text)]))]
    )


def search_response(*results):
    """A Google Search grounded response: each result is (title, uri)."""
    chunks = [types.GroundingChunk(web=types.GroundingChunkWeb(title=title, uri=uri)) for title, uri in results]
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=[types.Part.from_text(text="Found pages.")]),
                grounding_metadata=types.GroundingMetadata(grounding_chunks=chunks),
            )
        ]
    )
