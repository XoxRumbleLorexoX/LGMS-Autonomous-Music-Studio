"""Generate a local MIDI fixture for a disposable GarageBand trial. No DAW control."""

import argparse
import asyncio
import json

from federation import shutdown
from scores import arrange_score


async def make_trial(destination: str):
    """Write a four-bar harmonic exercise and three clearly marked placeholder tracks."""
    sections = [{"name": "Test", "bars": 4}]
    chords = [
        {"start": 4 * i, "duration": 4, "pitches": pitches, "velocity": 80}
        for i, pitches in enumerate(
            ([60, 64, 67], [60, 65, 69], [59, 62, 67], [60, 64, 67])
        )
    ]
    marker = [{"start": 0, "duration": 0.5, "pitch": 60, "velocity": 1}]
    parts = [{"name": "Chords", "program": 0, "clips": {"Test": chords}}]
    for name, patch in (
        ("Bass", {"program": 33}),
        ("Pluck", {"program": 24}),
        ("Drums", {"percussion": True}),
    ):
        parts.append({"name": "LGMS " + name, **patch, "clips": {"Test": marker}})
    result = await arrange_score(sections, parts, destination, "C major", "4/4", 100)
    if result["metadata"]["tracks"] != 5 or result["metadata"]["note_on_count"] != 15:
        raise ValueError("Unexpected fixture structure")
    return result


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", nargs="?", default="LGMS-Trial.mid")
    try:
        result = await make_trial(parser.parse_args().destination)
        print(json.dumps(result, indent=2))
    finally:
        await shutdown()


if __name__ == "__main__":
    asyncio.run(main())
