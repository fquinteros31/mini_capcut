from unicodedata import combining, normalize


def search_key(text):
    return "".join(char for char in normalize("NFKD", text.casefold()) if not combining(char))
