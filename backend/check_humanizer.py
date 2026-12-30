"""Try your humanizer settings on one made-up essay. Run from backend/:  python check_humanizer.py
Costs one actor run. Sends only the sample below, none of your data."""
import sys

from app import essay_flow

SAMPLE = ("Last spring I built a small Python tool for my robotics club that sorted 240 sensor logs by date. "
          "The first version was slow, so I profiled it and found it was reading every file twice. "
          "After I fixed that, the run time dropped from 12 minutes to 3. I learned to measure before I change code.")


def main() -> None:
    if not essay_flow.humanizer():
        sys.exit("The humanizer is off: set HUMANIZER_ACTOR and HUMANIZER_APIFY_TOKEN in .env")
    print(f"Actor: {essay_flow.humanizer()}\n\nBEFORE\n{SAMPLE}\n")
    try:
        text, items = essay_flow.call_humanizer(SAMPLE)
    except Exception as e:  # noqa: BLE001
        sys.exit(f"The actor didn't run: {e}")
    if not text:
        print("No known text field came back. The actor returned:")
        for k, v in (items[0].items() if items and isinstance(items[0], dict) else []):
            print(f"  {k} = {str(v)[:150]!r}")
        sys.exit("Put the name of the field holding the rewritten text in HUMANIZER_OUTPUT_FIELD, then run this again.")
    why = essay_flow.problem(SAMPLE, text)
    print(f"AFTER\n{text}\n\nFact check: {'FAILED, ' + why + ' (automa would keep the original)' if why else 'passed'}")


if __name__ == "__main__":
    main()
