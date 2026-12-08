import re
import sys

TOKEN = re.compile(
    r"(?P<comment>--[^\r\n]*|/\*[\s\S]*?\*/)"
    r"|(?P<string>'(?:''|[^'])*')"
    r'|(?P<quoted>"(?:""|[^"])*")'
    r"|(?P<word>[A-Za-z_][A-Za-z_0-9]*)"
    r"|(?P<number>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)"
    r"|(?P<symbol>::|>=|<=|<>|!=|[(),.;=<>+*/%-])"
    r"|(?P<other>\S)"
)
KEYWORDS = set('SELECT DISTINCT AS FROM JOIN LEFT RIGHT FULL INNER OUTER CROSS NATURAL ON WHERE AND OR NOT IS NULL IN LIKE ILIKE GROUP BY ORDER HAVING LIMIT OFFSET ASC DESC NULLS FIRST LAST VALUES COUNT CAST'.split())
UNSUPPORTED = {'CASE', 'BETWEEN', 'UNION', 'INTERSECT', 'EXCEPT', 'OVER', 'FILTER', 'WITH'}

def format_sql(sql):
    # Escape strings, dollar-quoted SQL and comments: leave unchanged.
    if '\\' in sql or '$' in sql:
        return sql
    matches = list(TOKEN.finditer(sql))
    if not matches or any(m.lastgroup in ('comment', 'other') for m in matches):
        return sql
    values = [m.group() for m in matches]
    words = [v.upper() if m.lastgroup == 'word' else v for v,m in zip(values,matches)]
    if words[0] != 'SELECT' or words.count('SELECT') != 1 or UNSUPPORTED.intersection(words):
        return sql
    if ';' in words[:-1]:
        return sql
    result = []
    depth = 0
    section = ''
    join_indent = 2
    values_block = False
    i = 0
    while i < len(words):
        word = words[i]
        val = values[i]
        prev = words[i-1] if i else ''
        nxt = words[i+1] if i+1 < len(words) else ''
        gap = sql[matches[i-1].end():matches[i].start()] if i else ''
        if i and matches[i-1].lastgroup == matches[i].lastgroup == 'string':
            return sql
        if i and not gap and matches[i-1].lastgroup == 'number' and matches[i].lastgroup == 'word':
            # Explicitly repair only the observed 0GROUP BY typo.
            if not (depth == 0 and prev == '0' and word == 'GROUP' and nxt == 'BY'):
                return sql
        if matches[i].lastgroup == 'word' and word in KEYWORDS:
            val = word
        # PostgreSQL folds unquoted UUID names to lowercase.
        if matches[i].lastgroup == 'word' and word == 'UUID':
            val = 'uuid'
        sep = ' ' if i else ''
        if depth == 0 and word in ('GROUP', 'ORDER') and nxt == 'BY':
            section = word + ' BY'
            result.append('\n' + section)
            i += 2
            continue
        if depth == 0 and (word == 'JOIN' or word in ('LEFT','RIGHT','FULL','INNER','CROSS','NATURAL')):
            j = i
            while j < len(words) and words[j] in ('LEFT','RIGHT','FULL','INNER','CROSS','NATURAL','OUTER'):
                j += 1
            if j < len(words) and words[j] == 'JOIN':
                join = ' '.join(words[i:j+1])
                section = 'JOIN'
                join_indent = len(join) - 2
                result.append('\n' + join)
                i = j+1
                continue
        if depth == 0 and word in ('SELECT','FROM','WHERE','HAVING','LIMIT','OFFSET'):
            section = word
            sep = '\n' if i else ''
        elif depth == 0 and word == 'ON' and section == 'JOIN':
            sep = '\n' + ' ' * join_indent
        elif depth == 0 and word in ('AND','OR') and section in ('JOIN','WHERE','HAVING'):
            sep = '\n' + ' ' * (join_indent - 1 if section == 'JOIN' else len(section)-3)
        elif depth == 0 and word == ',' and section in ('SELECT','GROUP BY','ORDER BY'):
            sep = '\n' + ' ' * (len(section)-1)
        elif word == 'VALUES' and depth == 1 and prev == '(' and section == 'FROM' and values_block:
            sep = '\n    '
        elif word == ')' and depth == 1 and values_block:
            sep = '\n'
            values_block = False
        elif word in (')', ',', '.', ';', '::') or prev in ('(', '.', '::'):
            sep = ''
        elif word == '(':
            if depth == 0 and prev == 'FROM' and nxt == 'VALUES':
                values_block = True
            if prev not in ('FROM','VALUES','IN','AS','SELECT','WHERE','ON','AND','OR','NOT',',','=', '>', '<', '>=', '<=', '<>', '!=') and matches[i-1].lastgroup == 'word':
                sep = ''
        # Preserve original adjacent operator symbols, and E'...' prefixes.
        if i and not gap and ((matches[i-1].lastgroup == 'word' and matches[i].lastgroup == 'string') or (matches[i-1].lastgroup == 'symbol' and matches[i].lastgroup == 'symbol' and prev not in ('(',')',',','.',';') and word not in ('(',')',',','.',';'))):
            return sql
        result.append(sep + val)
        if word == '(':
            depth += 1
        elif word == ')':
            depth -= 1
            if depth < 0:
                return sql
        i += 1
    if depth != 0:
        return sql
    output = ''.join(result)
    # Only layout and case of unquoted words may change.
    def signature(text):
        return [(m.lastgroup, m.group().upper() if m.lastgroup == 'word' else m.group()) for m in TOKEN.finditer(text)]
    return output if signature(output) == signature(sql) else sql

if __name__ == '__main__':
    sql = sys.stdin.buffer.read().decode('utf-8')
    sys.stdout.buffer.write(format_sql(sql).encode('utf-8'))
