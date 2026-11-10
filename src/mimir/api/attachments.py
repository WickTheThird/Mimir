"""Screenshots the operator attaches, read into text by the configured vision model."""

from __future__ import annotations

from typing import Any

from mimir.llm.base import GenerationOptions, LLMMessage, ModelError, Role

READ = """\
Transcribe every piece of text in this screenshot exactly as written: error messages, log
lines, stack traces, file paths and line numbers, pod, service and namespace names, commands,
HTTP statuses, ticket text. Keep the line breaks. Do not explain or fix anything. After the
transcription, one line starting "Shows:" saying what kind of screen it is."""

NO_VISION = (
    "A screenshot was attached, but no vision model is configured, so it was not read. "
    "Paste the text, or set `models.routing.vision` to a vision model profile "
    "(for example qwen2.5vl:7b in Ollama)."
)


def vision_alias(settings: Any) -> str:
    alias = getattr(settings.models.routing, "vision", "") or ""
    return alias if alias in settings.models.profiles else ""


async def read_images(router: Any, settings: Any, images: list[str]) -> tuple[str, str]:
    """The text in the screenshots, or why there is none. Never silent."""
    if not images:
        return "", ""
    if not vision_alias(settings):
        return "", NO_VISION
    texts = []
    for number, url in enumerate(images[:4], 1):
        message = LLMMessage(role=Role.USER, content=READ, images=[url])
        try:
            response = await router.chat(
                [message],
                task_class="vision",
                options=GenerationOptions(tools=[], temperature=0.0, max_tokens=1500),
                purpose="facade:image",
            )
        except ModelError as exc:
            return "", f"The screenshot could not be read: {exc.message}"
        text = (response.content or "").strip()
        if text:
            texts.append(text if len(images) == 1 else f"(screenshot {number})\n{text}")
    if not texts:
        return "", "The vision model returned no text for the screenshot."
    skipped = len(images) - 4
    note = (
        f"Only the first 4 screenshots were read; {skipped} more were not." if skipped > 0 else ""
    )
    return "\n\n".join(texts), note


__all__ = ["NO_VISION", "read_images", "vision_alias"]
