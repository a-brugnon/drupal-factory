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
    issue = json.load(sys.stdin)
    fields = issue['fields']
    out = '# %s - %s\n\n' % (issue['key'], fields['summary'])
    description = fields.get('description')
    if description:
        out += ''.join(flatten(node) + '\n' for node in description['content'])
    links = []
    for link in fields.get('issuelinks', []):
        other = link.get('outwardIssue') or link.get('inwardIssue')
        links.append((link['type']['name'], other['key']))
    out += '\n## Issue links\n' + json.dumps(links) + '\n'
    sys.stdout.write(out)


if __name__ == '__main__':
    main()
