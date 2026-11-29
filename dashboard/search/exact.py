import re
import unicodedata


def normalize_album_key(value):
    text = unicodedata.normalize("NFKC", value or "").casefold()
    return re.sub(r"[\s\-_–—:：·・/\\|,，.。'\"‘’“”()[\]{}]+", "", text)


def matches_exact_query(query, artist, title):
    query_key = normalize_album_key(query)
    artist_key = normalize_album_key(artist)
    title_key = normalize_album_key(title)
    if not query_key or not artist_key or not title_key:
        return False
    if query_key in {artist_key + title_key, title_key + artist_key}:
        return True
    if query_key.startswith(artist_key):
        rest = query_key[len(artist_key):]
        return bool(rest and (rest == title_key or rest in title_key or title_key in rest))
    if query_key.endswith(artist_key):
        rest = query_key[:-len(artist_key)]
        return bool(rest and (rest == title_key or rest in title_key or title_key in rest))
    return artist_key in query_key and title_key in query_key
