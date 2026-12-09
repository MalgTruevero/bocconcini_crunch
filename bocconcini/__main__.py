"""Ingresso da terminale: UN SOLO punto di ingresso anche da CLI.

    Uso:
        python3 -m bocconcini "domanda"          -> chiede al modello (ask)
        python3 -m bocconcini --split file.txt   -> stampa i chunk, senza server
        python3 -m bocconcini --check            -> dice se il server e' vivo
    """
import sys


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    from .client import ask, check_server_status, split_text, DEFAULT_BASE_URL
    if argv[0] == "--check":
        print(check_server_status(DEFAULT_BASE_URL))
        return 0
    if argv[0] == "--split":
        if len(argv) < 2:
            print("uso: python3 -m bocconcini --split file.txt", file=sys.stderr)
            return 2
        with open(argv[1], encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        chunks = split_text(text, argv[1])
        for i, ch in enumerate(chunks):
            print(f"--- chunk {i} [{ch.start}:{ch.end}] {ch.kind} ---")
            print(ch.text)
        print(f"{len(chunks)} chunk, nessuna informazione persa.")
        return 0
    print(ask(" ".join(argv)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
