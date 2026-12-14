"""Direct-to-file writers for the library content the IPC API cannot create.

Two things the parts routine needs have no IPC command in KiCad 11: adding a
symbol to a ``.kicad_sym`` and attaching a 3D model to a library footprint.
These modules write those two things to the library files instead, leaving
every other byte of the file alone.
"""
