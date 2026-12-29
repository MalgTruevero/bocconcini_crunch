"""Ingresso da terminale: UN SOLO punto di ingresso anche da CLI.

    Uso:
        python3 -m bocconcini "domanda"          -> chiede al modello (ask)
        python3 -m bocconcini --split file.txt --max-chars N --max-tokens N
                                             -> stampa i chunk, senza server (tetti espliciti, nessun default inventato)
        python3 -m bocconcini --check            -> dice se il server e' vivo
        python3 -m bocconcini --update           -> aggiorna bocconcini via pip (azione esplicita dell'utente)
    """
import sys


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    from .client import ask, check_server_status, split_text, update_now, DEFAULT_BASE_URL
    if argv[0] == "--update":
        try:
            print(update_now())
        except Exception as exc:
            print("update failed: %s" % exc, file=sys.stderr)
            return 1
        return 0
    if argv[0] == "--check":
        print(check_server_status(DEFAULT_BASE_URL))
        return 0
    if argv[0] == "--split":
        if len(argv) < 2:
            print("uso: python3 -m bocconcini --split file.txt", file=sys.stderr)
            return 2
        opts = {}
        rest = argv[2:]
        while rest:
            if rest[0] in ("--max-chars", "--max-tokens") and len(rest) >= 2:
                opts[rest[0][2:].replace("-", "_")] = int(rest[1]); rest = rest[2:]
            else:
                print("uso: python3 -m bocconcini --split file.txt --max-chars N --max-tokens N", file=sys.stderr)
                return 2
        if "max_chars" not in opts or "max_tokens" not in opts:
            print("uso: python3 -m bocconcini --split file.txt --max-chars N --max-tokens N "
                  "(tetti espliciti obbligatori, nessun default inventato)", file=sys.stderr)
            return 2
        with open(argv[1], encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        chunks = split_text(text, argv[1], **opts)
        for i, ch in enumerate(chunks):
            print(f"--- chunk {i} [{ch.start}:{ch.end}] {ch.kind} ---")
            print(ch.text)
        print(f"{len(chunks)} chunk, nessuna informazione persa.")
        return 0
    print(ask(" ".join(argv)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
