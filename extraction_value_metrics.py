"""Supplementary boundary comparison; never used to authorize model deployment."""

from extraction_ml import span_metrics

POLICY = 'outer_parentheses_v1'
WRAPPED_FIELDS = {'classroom', 'annotation', 'part', 'subgroup'}


def balanced(text):
    depth = 0
    for char in text:
        depth += (char == '(') - (char == ')')
        if depth < 0:
            return False
    return depth == 0


def value_span(raw, span):
    """Keep positions: identical values at different occurrences cannot match."""
    start, end = span['start'], span['end']
    if span['field'] not in WRAPPED_FIELDS:
        return dict(span)
    while start < end:
        if raw[start].isspace():
            start += 1
        elif raw[end - 1].isspace():
            end -= 1
        elif raw[start] == '(' and raw[end - 1] == ')' and balanced(raw[start + 1:end - 1]):
            start, end = start + 1, end - 1
        elif raw[start] == '(' and balanced(raw[start + 1:end]):
            start += 1
        elif raw[end - 1] == ')' and balanced(raw[start:end - 1]):
            end -= 1
        else:
            break
    # An empty/meaningless prediction must not disappear from the score.
    if start == end:
        return dict(span)
    return dict(span, start=start, end=end, text=raw[start:end])


def value_metrics(rows):
    normalized = [dict(row, **{key: [value_span(row['raw_cell'], span) for span in row[key]]
        for key in ('expected_spans', 'predicted_spans')}) for row in rows]
    return span_metrics(normalized) if rows else None
