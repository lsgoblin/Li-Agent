from ...builtin.registry import CommandAction


def command(args, has_session):
    if args or not has_session:
        raise ValueError("请在已有会话使用 /todo")
    return CommandAction.READ_SESSION, "", None
