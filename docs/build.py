"""Build the offline handbook from this folder's Markdown, diagrams and linked source files.
Run python docs/build.py from the project root. No third-party dependencies.
"""
import base64
from html import escape
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
chapters = [HERE/'README.md', *sorted(HERE.glob('[0-9][0-9]-*.md'))]
ids = {p.name: i for i, p in enumerate(chapters)}
titles = ['先读这张地图','模拟数据与表','Spring Batch 入门','ETL 与失败恢复','特征与模型训练','FastAPI 与解释','发注量试算','前端与人工审批','历史回测与 ROI','动手实验与排错','源码地图与术语']
sources = {}
figures = {}


def link(match):
    name, url = match.groups()
    if url == 'index.html':
        return '<a href="#c0">index.html</a>'
    if url.startswith('http://127.0.0.1:'):
        return f'<a href="{url}" target="_blank" rel="noopener">{name} ↗</a>'
    path, _, line = url.partition('#L')
    dest = (HERE / path).resolve()
    if not dest.is_relative_to(ROOT) or not dest.is_file():
        raise ValueError(url)
    if path in ids:
        return f'<a href="#c{ids[path]}">{name}</a>'
    if path.startswith('figures/'):
        if path not in figures:
            ET.parse(dest)
            figures[path] = base64.b64encode(dest.read_bytes()).decode()
        return f'<button type="button" data-fig="{path}">{name} ↗</button>'
    if dest.suffix == '.md':
        return f'<a href="{url}" target="_blank">{name} ↗</a>'
    if dest.suffix not in {'.java','.sql','.properties','.py','.ts','.json','.yml','.txt','.html','.css','.xml','.mjs'}:
        raise ValueError(url)
    filename = dest.relative_to(ROOT).as_posix()
    if filename not in sources:
        sources[filename] = dest.read_text(encoding='utf-8').splitlines()
    n = int(line or '1')
    assert 1 <= n <= len(sources[filename]), url
    return f'<button class="src" data-src="{filename}" data-line="{n}">{name} ↗</button>'


def inline(value):
    pieces = escape(value.strip(), quote=False).split(chr(96))
    assert len(pieces) % 2 == 1, value
    for i, part in enumerate(pieces):
        if i % 2:
            pieces[i] = '<code>'+part+'</code>'
        else:
            part = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', link, part)
            pieces[i] = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', part)
    return ''.join(pieces)


def render(file, num):
    lines = file.read_text(encoding='utf-8').splitlines()
    out = [f'<article id="c{num}"><header>MISEFLOW　/　CVS LAB　　 {num:02}　·　{titles[num]}</header>']
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line or line.startswith('[返回目录]'):
            continue
        if line.startswith('# '):
            out.append('<h1>'+inline(line[2:])+'</h1>')
        elif line.startswith('## '):
            if line.startswith('## 3.') and num == 6:
                out.append(calculator)
            out.append('<h2>'+inline(line[3:])+'</h2>')
        elif line.startswith('!['):
            alt, path = re.fullmatch(r'!\[(.*?)\]\((.*?)\)', line).groups()
            inline(line[1:])
            out.append(f'<figure><button type="button" data-fig="{path}" aria-label="放大 · {alt}"><img alt="{alt}" src="data:image/svg+xml;base64,{figures[path]}"></button><figcaption>{alt}　·　点击放大</figcaption></figure>')
        elif line.startswith(chr(96)*3):
            j = lines.index(chr(96)*3, i)
            code = escape('\n'.join(lines[i:j]))
            out.append(f'<pre><small>{line[3:]}</small><code>{code}</code></pre>')
            i = j+1
        elif line.startswith('|'):
            rows = [line]
            while i < len(lines) and lines[i].startswith('|'):
                rows.append(lines[i])
                i += 1
            out.append('<div class="table"><table>')
            for j, row in enumerate(rows):
                if j == 1:
                    continue
                tag = 'td' if j else 'th'
                cells = row.strip('|').split('|')
                assert len(cells) == len(rows[0].strip('|').split('|')), row
                out.append('<tr>'+''.join(f'<{tag}>'+inline(c)+f'</{tag}>' for c in cells)+'</tr>')
            out.append('</table></div>')
        elif line.startswith('- '):
            out.append('<ul><li>'+inline(line[2:])+'</li>')
            while i < len(lines) and lines[i].startswith('- '):
                out.append('<li>'+inline(lines[i][2:])+'</li>')
                i += 1
            out.append('</ul>')
        elif line.startswith('> '):
            out.append('<blockquote>'+inline(line[2:])+'</blockquote>')
        else:
            out.append('<p>'+inline(line)+'</p>')
    prev = f'<a href="#c{num-1}">← {titles[num-1]}</a>' if num else ''
    nxt = (num+1) % len(chapters)
    out.append(f'<footer>{prev}<a href="#c{nxt}">{titles[nxt]} →</a></footer></article>')
    return '\n'.join(out)


calculator = """<section id="demo"><h3>发注量试算　<button id="reset">恢复原例</button></h3>
<div class="grid">
<label>AI 预测量<input id="demand" type="number" value="8.889" min="0" step="0.001"></label>
<label>闭店库存<input id="stock" type="number" value="9" min="0" step="1"></label>
<label>保质天数<input id="life" type="number" value="2" min="1" step="1"></label>
</div><div id="calc" aria-live="polite"></div>
<small>固定七天销量和波动，按本章公式演示。使用浏览器浮点数，实际以 Java 的十进制计算为准。</small></section>"""

assert len(chapters) == len(titles)
nav = ''.join(f'<a href="#c{i}"><span>{i:02}</span>{title}</a>' for i, title in enumerate(titles))
body = '\n'.join(render(p, i) for i, p in enumerate(chapters))
page = (HERE/'reader.html.in').read_text(encoding='utf-8')
for key, value in [('NAV',nav),('BODY',body),('FIGURES',json.dumps(figures)),
                   ('SOURCES',json.dumps(sources,ensure_ascii=False).replace('<',r'\u003c'))]:
    page = page.replace('%%'+key+'%%',value)
(HERE/'index.html').write_text(page, encoding='utf-8')
print(len(chapters), 'chapters,', len(figures), 'diagrams,', len(sources), 'linked source files')
