"""Read a web page the way the browser runs it.

A page's own script lives beside it as web_pages/<page>.js (loaded with
<script src="/pages/<page>.js">). page_text() puts that file back inline,
so a test can look at the page and its code as one text, as it did when
the script sat in the page.
"""
import os
import re

PAGES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'web_pages')


def page_text(name):
    with open(os.path.join(PAGES, name), encoding='utf-8') as f:
        html = f.read()
    own = os.path.splitext(name)[0] + '.js'

    def inline(m):
        with open(os.path.join(PAGES, own), encoding='utf-8') as f:
            return '<script>' + f.read() + '</script>'
    return re.sub(r'<script src="/pages/' + re.escape(own) + r'"></script>', inline, html)
