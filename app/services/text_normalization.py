"""Conservative speech/text normalization for product-spec matching."""
import re


NUMBER_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13",
    "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17",
    "eighteen": "18", "nineteen": "19", "twenty": "20",
}
TENS_WORDS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}

UNIT_ALIASES = {
    "w": "watt", "watt": "watt", "watts": "watt",
    "gb": "gigabyte", "gigabyte": "gigabyte", "gigabytes": "gigabyte",
    "mah": "milliamp-hour", "milliamp": "milliamp-hour", "milliamps": "milliamp-hour",
    "mp": "megapixel", "megapixel": "megapixel", "megapixels": "megapixel",
    "hz": "hertz", "hertz": "hertz",
    "inch": "inch", "inches": "inch",
}


def normalize_match_text(value: str) -> str:
    """Normalize equivalent spoken/written specification forms, conservatively."""
    value = value.casefold().replace("–", "-").replace("—", "-")
    # Convert compact specifications such as 45W and 12GB into two tokens.
    value = re.sub(r"(?<=\d)(?=[a-z])", " ", value)
    value = re.sub(r"(?<=[a-z])(?=\d)", " ", value)
    tokens = _collapse_number_words(re.findall(r"[a-z]+|\d+(?:\.\d+)?", value))
    normalized = [UNIT_ALIASES.get(token, token) for token in tokens]
    return " ".join(normalized)


def _collapse_number_words(tokens: list[str]) -> list[str]:
    output: list[str] = []
    index = 0
    small_numbers = {word: int(number) for word, number in NUMBER_WORDS.items()}
    while index < len(tokens):
        if tokens[index] not in small_numbers and tokens[index] not in TENS_WORDS:
            output.append(tokens[index])
            index += 1
            continue
        current = 0
        total = 0
        cursor = index
        consumed = False
        while cursor < len(tokens):
            token = tokens[cursor]
            if token in small_numbers:
                current += small_numbers[token]
            elif token in TENS_WORDS:
                current += TENS_WORDS[token]
            elif token == "hundred" and consumed:
                current = max(1, current) * 100
            elif token == "thousand" and consumed:
                total += max(1, current) * 1000
                current = 0
            elif token == "and" and consumed and cursor + 1 < len(tokens) and (tokens[cursor + 1] in small_numbers or tokens[cursor + 1] in TENS_WORDS):
                cursor += 1
                continue
            else:
                break
            consumed = True
            cursor += 1
        output.append(str(total + current))
        index = cursor
    return output


def normalized_phrase_present(text: str, phrase: str) -> bool:
    normalized_text = normalize_match_text(text)
    normalized_phrase = normalize_match_text(phrase)
    if not normalized_text or not normalized_phrase:
        return False
    return bool(re.search(rf"(?:^|\s){re.escape(normalized_phrase)}(?:$|\s)", normalized_text))
