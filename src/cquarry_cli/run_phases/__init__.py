"""The acquisition-phase modules behind ``cquarry_cli.run`` (#153).

``run`` stays the facade: it holds ``dispatch_run``, ``_run``, and
the seam bindings the tests patch, and resolves every historical
name from the modules here. Import ``cquarry_cli.run``, never the
modules below, when the patched seams matter.
"""
