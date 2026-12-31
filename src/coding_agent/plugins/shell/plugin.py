from .bash import create_bash_tool


def register(ctx):
    workspace = ctx.config["workspace"]
    options = ctx.config["options"]
    path = ctx.config["path"]
    encoding = ctx.config["encoding"]
    tool = create_bash_tool(workspace, options=options, shell_path=path, fallback_encoding=encoding)
    ctx.tools.register(ctx.config["bind"](tool), summary="Run command (timeout in seconds).",
                       guidance="Run builds and tests here. Await required approval. Check exit_code=N. Investigate failures and timeouts.")
