#!/usr/bin/env python3
"""Flatten a Jira issue (REST v3 JSON on stdin) into plain text on stdout.

Reads the output of `jira.sh <TICKET> get` and prints the ticket key and summary,
the description (Atlassian Document Format flattened to text, tables as `| a | b |`
rows, list items as `- item`) and the issue links.

Usage:
  bash ${CLAUDE_PLUGIN_ROOT}/scripts/jira.sh <TICKET> get \
    | python3 -I ${CLAUDE_PLUGIN_ROOT}/scripts/jira-adf-to-text.py
"""
import json
import sys


def flatten(node):
    kind = node.get('type')
    if kind == 'text':
        return node['text']
    if kind == 'table':
        rows = []
        for row in node['content']:
            cells = [''.join(flatten(c) for c in cell['content']).strip() for cell in row['content']]
            rows.append('| ' + ' | '.join(cells) + ' |')
        return '\n'.join(rows)
    content = ''.join(flatten(child) for child in node.get('content', []))
    if kind in ('paragraph', 'heading'):
        return content + '\n'
    if kind == 'listItem':
        return '- ' + content.strip() + '\n'
    return content


def main():
    raw = sys.stdin.read()
    if not raw.strip():
        sys.stderr.write('ERROR: no issue JSON on stdin (jira.sh failed: see its error above)\n')
        return 4
    issue = json.loads(raw)
    fields = issue['fields']
    out = '# %s - %s\n\n' % (issue['key'], fields['summary'])
    status = (fields.get('status') or {}).get('name')
    parent = (fields.get('parent') or {}).get('key')
    if status or parent:
        out += 'Status: %s%s\n\n' % (status or '?', '; parent: %s' % parent if parent else '')
    description = fields.get('description')
    if description:
        out += ''.join(flatten(node) + '\n' for node in description['content'])
    out += '\n## Issue links\n'
    links = fields.get('issuelinks') or []
    for link in links:
        if link.get('outwardIssue'):
            other, verb = link['outwardIssue'], link['type'].get('outward', link['type']['name'])
        else:
            other, verb = link['inwardIssue'], link['type'].get('inward', link['type']['name'])
        other_status = ((other.get('fields') or {}).get('status') or {}).get('name', '?')
        out += '- %s %s (%s, %s)\n' % (verb, other['key'], link['type']['name'], other_status)
    if not links:
        out += 'None.\n'
    sys.stdout.write(out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
