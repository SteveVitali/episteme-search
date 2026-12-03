"""``python -m es.extract [socket path]``: the extract service (spec Part 04 §4.6; Part 03 §3.1)."""

import sys

from es.extract.service import main

sys.exit(main())
