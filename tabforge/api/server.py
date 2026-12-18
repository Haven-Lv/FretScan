"""Start the optional local editor."""


def configure(parser):
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")


def serve(args):
    import webbrowser
    from threading import Timer

    import uvicorn

    from .app import app

    if not args.no_browser:
        host = f"[{args.host}]" if ":" in args.host else args.host
        timer = Timer(1.0, webbrowser.open, args=(f"http://{host}:{args.port}",))
        timer.daemon = True
        timer.start()
    uvicorn.run(app, host=args.host, port=args.port)
