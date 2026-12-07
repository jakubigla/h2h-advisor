"""The cockpit (ADRs 0002, 0003): one local page with every H2H league's advisors.

``model`` builds what the pages show with a cache-only Advisor when ``h2h-advisor refresh``
generates the snapshot, and loads that snapshot for the server; ``render`` turns it into
HTML, ``server`` serves it on 127.0.0.1 until idle, and ``launch`` starts or reuses that
server for ``h2h-advisor cockpit`` and the ``open_cockpit`` tool. Standard library only
(``http.server``, ``html``); nothing here opens a browser session or loads a page from any
site.
"""
