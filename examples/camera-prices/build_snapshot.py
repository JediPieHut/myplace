"""Turn an approved local EUR listings file into a Camera prices snapshot."""

import argparse
import json
from pathlib import Path


MAX_PRICE = 2**53 - 1
FIELDS = {'model', 'condition', 'price'}


def build_snapshot(rows, ceiling):
    if not 0 <= ceiling <= MAX_PRICE:
        raise ValueError('Budget must be a nonnegative whole EUR amount')
    if not isinstance(rows, list) or len(rows) > 1000:
        raise ValueError('Expected an array of up to 1000 listings')
    for row in rows:
        if (not isinstance(row, dict) or row.keys() != FIELDS
                or any(not isinstance(row[key], str) or not row[key].strip() or len(row[key]) > 120
                       for key in ('model', 'condition'))
                or type(row['price']) is not int or not 0 <= row['price'] <= MAX_PRICE):
            raise ValueError('Each listing needs a model, condition and nonnegative whole EUR price')
    ordered = sorted(rows, key=lambda row: (row['price'], row['model']))
    matches = sum(row['price'] <= ceiling for row in ordered)
    alerts = []
    if matches:
        noun = 'listing' if matches == 1 else 'listings'
        alerts.append({'level': 'info', 'message': f'{matches} {noun} at or below {ceiling} EUR.'})
    elif ordered:
        alerts.append({'level': 'warning', 'message': f'No listings at or below {ceiling} EUR.'})
    return {
        'metrics': {'listings': len(ordered), 'lowest': ordered[0]['price'] if ordered else None,
                    'under-ceiling': matches},
        'rows': ordered,
        'alerts': alerts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('listings', type=Path)
    parser.add_argument('--ceiling', type=int, required=True, help='Budget in whole EUR')
    args = parser.parse_args()
    try:
        snapshot = build_snapshot(json.loads(args.listings.read_text(encoding='utf-8')), args.ceiling)
    except (ValueError, OSError) as exc:
        parser.exit(1, f'camera-prices: {exc}\n')
    print(json.dumps(snapshot, ensure_ascii=False))


if __name__ == '__main__':
    main()
