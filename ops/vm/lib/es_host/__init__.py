"""Host tools of Part 09 that run on the VM (systemd units and the operator's commands), not in a container.

Layout (ADR-071, decision 1): ``ops/vm/bin/`` holds the executables, ``ops/vm/lib/es_host/`` their modules,
``ops/vm/systemd/`` the units and timers, ``ops/vm/ops-agent/`` the Ops Agent configuration. On the VM the host
files are installed under ``/opt/es/host/`` (RB-10): ``bin/`` and ``lib/`` as here, and the release's
``es/__init__.py`` and ``es/clock.py`` under ``lib/es/``, so a host tool reads the time through ``es.clock`` like
every other module (I-12). Units run ``/usr/bin/python3 -P /opt/es/host/bin/<tool>`` with
``PYTHONPATH=/opt/es/host/lib``. The modules use the standard library only and Debian 13's Python (3.13).
"""
