from ...tools.shell.bash import create_bash_tool


def register(ctx, workspace, options, path, encoding):
    tool = create_bash_tool(workspace, options=options, shell_path=path, fallback_encoding=encoding)
    ctx.tools.register(tool, summary="Run command (timeout in seconds).",
                       guidance="Run builds and tests here. Await required approval. Check exit_code=N. Investigate failures and timeouts.")
