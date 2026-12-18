from ...core.tools.bash import create_bash_tool


def register(ctx, workspace, options, path, encoding):
    tool = create_bash_tool(workspace, options=options, shell_path=path, fallback_encoding=encoding)
    ctx.tools.register(tool, summary="Run a Bash command.",
                       guidance="Use command and optional timeout in seconds. Wait for required approval.")
