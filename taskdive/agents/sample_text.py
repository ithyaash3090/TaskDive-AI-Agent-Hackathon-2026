"""Local sample prose for Notepad requests that specify only a word count."""

import random
import re

from taskdive.agents.desktop_language import (
    ENDING,
    NUMBERS,
    SMALL,
    TENS,
    RejectedCommand,
)


_SMALL_COUNT = (
    rf"(?:(?:{'|'.join(TENS)})[ -](?:{'|'.join(SMALL[1:10])})|{'|'.join(NUMBERS)})"
)
_COUNT = (
    rf"(?:[0-9]+|(?:a|one|two) hundred(?: (?:and )?{_SMALL_COUNT})?|{_SMALL_COUNT})"
)
_INTRO = r"(?:an? )?(?:(?:short|random|sample|brief|quick|simple|general|nice|good|basic|casual|dummy|placeholder) )?(?:(?:self[ -]?)?intro(?:duction)?|paragraph|context|content|message|note|text|lines?|writeup|write-up|matter|draft)"
_WORDS = re.compile(
    rf"(?:me )?(?:(?:an? )?(?:exactly |about |around )?({_COUNT})[ -](?:random |sample |short |simple |quick |brief )?(?:words?|lines?)"
    rf"(?: (?:of |as )?{_INTRO}| of (?:random |sample |short |simple |any |some )?(?:text|content|context)| in (?:complete |random |simple )?sentences)?"
    rf"|{_INTRO}(?: (?:in |of )?({_COUNT}) words?)?"
    rf"|(?:anything|something)(?: (?:random|short|nice|good|simple|quick|brief|general|meaningful))?"
    rf"|(?:any|some|random|sample|dummy|placeholder)(?: (?:random|short|nice|good|simple|quick|brief|general|basic))? (?:context|content|text|words|lines|message|note|notes|stuff|matter|thing|topic|paragraph|draft))"
)
_BARE_GENERIC = re.compile(
    r"(?:anything|something|context|content|note|notes|text|message|draft)(?:\s+(?:else|here|there|nice|good|short|simple|quick|brief|random))?",
    re.I,
)


def sample_request(text: str) -> str | None:
    """Recognize complete, topic-free requests only. Quoted text bypasses this."""
    text = ENDING.sub("", " ".join(text.lower().split()).rstrip(".,!?"))
    match = _WORDS.fullmatch(text)
    if not match:
        if _BARE_GENERIC.fullmatch(text):
            return sample_intro(50)
        return None
    default_count = "50" if any(k in text for k in ("context", "content", "message", "note", "stuff", "anything", "something")) else "100"
    number = match[1] or match[2] or default_count
    if number.isdecimal():
        count = int(number)
    else:
        count = 0
        for word in number.replace("-", " ").split():
            if word == "hundred":
                count *= 100
            elif word != "and":
                count += 1 if word == "a" else NUMBERS[word]
    return sample_intro(count)


# Each observation stands on its own, so we can sample without replacement.
_OBSERVATIONS = (
    "I learned to draw by copying pictures from library books.",
    "My desk sits beside a window overlooking a little bakery.",
    "Most mornings I wake up to the smell of fresh bread.",
    "I carry a tiny sketchbook wherever I go.",
    "My pockets are usually full of pencils and loose change.",
    "I draw in ink because mistakes often become interesting details.",
    "My favorite subjects are people waiting for the bus.",
    "I once spent an entire afternoon drawing a crooked bicycle.",
    "Rainy mornings are perfect for painting reflections in the street.",
    "On Sundays I take the long way home through the market.",
    "The flower seller always saves me a seat beside her stall.",
    "I know most of the neighborhood dogs by name.",
    "I like finding little patches of green between tall buildings.",
    "Sometimes I sketch the same corner in all four seasons.",
    "My latest project is an illustrated map of my neighborhood.",
    "I love listening to strangers tell stories about this town.",
    "I collect the names of streets that no longer exist.",
    "I keep old train tickets tucked between the pages of my journals.",
    "A local printer taught me how to bind books by hand.",
    "I send my friends postcards painted by hand.",
    "Every summer I teach a drawing class in the park.",
    "Young artists always spot things I would have missed.",
    "One day I hope to illustrate a book for children.",
)

# Finish with a whole sentence instead of cutting one off or padding the text.
_ENDINGS = (
    "Welcome!",
    "Hello there!",
    "Thanks for reading.",
    "Glad to meet you.",
    "I hope we meet soon.",
    "I would love to hear more.",
    "I would love to hear your story.",
    "Tell me about your favorite place in town.",
    "Perhaps we can go for a walk together someday.",
    "I hope you get to see my neighborhood one day.",
    "I would love to see your favorite corner of the world.",
    "Next time we meet, I hope you bring your own sketchbook along.",
    "Maybe one day we can sit down together and draw the same view.",
    "If you ever visit my town, I would love to show you around myself.",
)


def sample_intro(count: int) -> str:
    if not 1 <= count <= 200:
        raise RejectedCommand("Choose between 1 and 200 words for sample text.")
    if count <= len(_ENDINGS):
        return _ENDINGS[count - 1]

    name = random.choice(("Maya", "Arun", "Sam", "Nina", "Leo", "Kai"))
    opening = f"Hello, my name is {name} and I love drawing."
    # Sample without replacement but keep the narrative order.
    selected = []
    remaining = count - len(opening.split())
    indices = range(len(_OBSERVATIONS))
    for index in random.sample(indices, len(indices)):
        if remaining <= len(_ENDINGS):
            break
        selected.append(index)
        remaining -= len(_OBSERVATIONS[index].split())
    body = [_OBSERVATIONS[i] for i in sorted(selected)]
    return " ".join([opening, *body, _ENDINGS[remaining - 1]])
