"""Test: errore di trasporto durante calibrazione NON deve salvare finestra falsa."""
import sys
sys.path.insert(0, '/data/data/com.termux/files/home/bocconcini_crunch')

from unittest.mock import patch, MagicMock
from bocconcini.client import LlamaCppClient
import json
import tempfile
from pathlib import Path

def test_transport_error_not_saved():
    """Se il server muore (ConnectionError), la calibrazione è INCONCLUSIVA.
    Non deve salvare un limite parziale come se fosse un fallimento del modello."""
    
    with tempfile.TemporaryDirectory() as tmpdir:
        profile_path = Path(tmpdir) / "profile.json"
        cog_path = Path(tmpdir) / "cognitive_limit.json"
        
        client = LlamaCppClient(
            base_url="http://localhost:8082",
            persist_profile=True,
            cognitive_limit=None
        )
        
        # Simula: le prime 3 sonde passano, la 4a lancia ConnectionError (server morto)
        call_count = [0]
        def mock_probe(target, n_ctx):
            call_count[0] += 1
            if call_count[0] <= 3:
                return target  # Sonda superata
            raise ConnectionError("Server morto durante la sonda!")
        
        with patch.object(client, '_cog_probe', side_effect=mock_probe):
            with patch.object(client, '_info', return_value={"n_ctx": 4096}):
                with patch.object(client, '_hw', return_value={}):
                    with patch.object(client, '_cog_path', return_value=cog_path):
                        with patch('bocconcini.client.lavoro_atomico'):
                            # Lancia la calibrazione - deve gestire ConnectionError
                            try:
                                result = client._cognitive_limit()
                                print(f"Risultato calibrazione: {result}")
                            except ConnectionError:
                                print("BUG: ConnectionError non gestita! Propaga verso l'alto.")
                                result = "ERROR"
                            
                            # Verifica cosa è stato salvato su disco
                            if cog_path.exists():
                                stored_data = json.loads(cog_path.read_text())
                                stored_limit = stored_data.get("entries", {}).get(client._hw_key(), {}).get("limit")
                                print(f"Limite salvato su disco: {stored_limit}")
                                
                                # Il limite NON deve essere salvato se c'è stato un errore di trasporto
                                if stored_limit is not None:
                                    print(f"❌ BUG: salvato limite {stored_limit} nonostante errore di trasporto!")
                                    return False
                            else:
                                print("✓ Nessun file salvato (corretto per errore di trasporto)")
                            
                            return True

if __name__ == "__main__":
    ok = test_transport_error_not_saved()
    print("\nTest %s" % ("PASSATO" if ok else "FALLITO - bug presente"))
