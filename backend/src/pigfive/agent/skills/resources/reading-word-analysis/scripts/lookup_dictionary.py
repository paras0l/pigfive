"""Look up a word in Pigfive's bundled English-Chinese dictionary."""

import argparse
import json
from dataclasses import asdict

from pigfive.reading.word_analysis import analyze_word, dictionary_fields


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("word", help="English word as it appears in the text")
    parser.add_argument("--context", default="", help="Original sentence or paragraph")
    parser.add_argument("--start", type=int, help="Zero-based selection offset for a repeated word")
    args = parser.parse_args()
    analysis = analyze_word(args.word, args.context, selection_start=args.start)
    if analysis is None:
        if args.start is not None:
            parser.error("--start must point to the selected word in --context")
        parser.error("select one English word")
    entry = analysis.entry
    result = {
        "word": analysis.word,
        "start": analysis.start,
        "dictionary": (
            {
                "headword": entry.headword,
                "provider_ref": entry.provider_ref,
                "fields": dictionary_fields(entry),
            }
            if entry
            else None
        ),
        "contextual_sense": asdict(analysis.sense) if analysis.sense else None,
        "status": (
            "not_found" if entry is None else "resolved" if analysis.sense else "needs_context"
        ),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
