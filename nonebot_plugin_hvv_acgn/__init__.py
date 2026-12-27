"""Register matchers only when loaded by NoneBot, not by the offline catalog CLI."""

# NoneBot sets __plugin__ before executing the plugin package.
if "__plugin__" in globals():
    from ._plugin import __plugin_meta__ as __plugin_meta__
