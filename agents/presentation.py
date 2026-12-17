def format_results_table(rows):
    headers = list(rows[0])
    lines = ['| ' + ' | '.join(headers) + ' |', '| ' + ' | '.join('---' for _ in headers) + ' |']
    for row in rows:
        cells = [str(row.get(header, '—')).replace('|', r'\|').replace('\n', ' ') for header in headers]
        lines.append('| ' + ' | '.join(cells) + ' |')
    return '\n'.join(lines)
