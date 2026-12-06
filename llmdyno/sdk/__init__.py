# pyright: strict, reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false, reportUnknownLambdaType=false
"""The Python API, one module per area (mirroring llmdyno/services). The public names are gathered in
llmdyno.lib and exported lazily by the llmdyno package; see _core.py for the conventions every module follows."""

# The version of the public API that programs building on LLMDyno rely on (llmdyno.API_VERSION). It changes only when
# that surface does: the minor part for additions, the major part for a change that can break a caller. The surface is
# what docs/BUILDING_ON.md lists, and tests/test_public_api.py fails when it changes without this changing with it.
API_VERSION = "1.0"
