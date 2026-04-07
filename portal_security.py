from __future__ import annotations  # Abilita annotazioni di tipo posticipate per evitare riferimenti anticipati.

import csv  # Serve per esportare i log di audit in formato CSV.
import hashlib  # Serve per verificare e migrare i vecchi hash SHA-256 esistenti.
import io  # Serve per costruire buffer in memoria per export e cifratura.
import json  # Serve per serializzare gli eventi di audit in JSON Lines.
from datetime import datetime, timedelta, timezone  # Serve per timestamp UTC e retention dei log.
from pathlib import Path  # Serve per gestire i percorsi del file di audit.
from typing import Any  # Serve per tipizzare payload eterogenei.

from argon2 import PasswordHasher  # Usa Argon2id per l'hashing robusto delle password.
from argon2.exceptions import InvalidHashError, VerifyMismatchError  # Gestisce hash legacy o non validi in modo sicuro.
from cryptography.fernet import Fernet, InvalidToken  # Fornisce cifratura simmetrica autenticata per file e campi sensibili.

from config import LOCAL_CACHE_DIR, PORTAL_AUDIT_RETENTION_DAYS, PORTAL_COMPLIANCE_VERSION, PORTAL_ENCRYPTION_KEY  # Importa solo configurazioni di sicurezza lette da env.


_FILE_MAGIC_PREFIX = b"FRTENC1:"  # Marca i file cifrati a riposo senza introdurre schema aggiuntivo nel database.
_TEXT_MAGIC_PREFIX = "encv1:"  # Marca i campi testuali cifrati a riposo nello storage applicativo.


class PortalSecurity:  # Incapsula audit, cifratura e gestione password del portale in un solo punto.
    def __init__(self, cache_dir: str | Path = LOCAL_CACHE_DIR) -> None:  # Inizializza il helper di sicurezza con directory cache configurabile.
        self.cache_dir = Path(cache_dir)  # Normalizza il percorso della cache come oggetto Path.
        self.cache_dir.mkdir(parents=True, exist_ok=True)  # Garantisce che la directory esista prima di scrivere log o artefatti.
        self.audit_log_path = self.cache_dir / "portal_audit.jsonl"  # Definisce il file locale/server-side dei log di audit.
        self.password_hasher = PasswordHasher()  # Istanzia Argon2id con i parametri sicuri di default della libreria.
        self.fernet = self._build_fernet(PORTAL_ENCRYPTION_KEY)  # Costruisce il cifratore solo se una chiave valida e presente in env.

    @staticmethod  # La costruzione del cifratore non dipende dallo stato dell'istanza.
    def _build_fernet(raw_key: str | None) -> Fernet | None:  # Restituisce un oggetto Fernet valido o None se la cifratura non e attivabile.
        clean_key = str(raw_key or "").strip()  # Normalizza la chiave letta da env rimuovendo spazi o valori nulli.
        if not clean_key:  # Se manca la chiave non si abilita cifratura trasparente a riposo.
            return None  # Il chiamante potra continuare a funzionare ma senza cifratura applicativa.
        try:  # Prova a costruire il cifratore verificando che la chiave abbia formato Fernet corretto.
            return Fernet(clean_key.encode("utf-8"))  # Crea il cifratore autenticato con la chiave fornita.
        except Exception:  # Intercetta qualunque formato invalido della chiave.
            return None  # Disabilita la cifratura invece di introdurre stato parziale o corrotto.

    @staticmethod  # La serializzazione temporale non dipende dallo stato dell'istanza.
    def utc_now() -> str:  # Restituisce un timestamp UTC coerente per audit e metadati.
        return datetime.now(timezone.utc).isoformat()  # Usa formato ISO-8601 in UTC per essere leggibile e ordinabile.

    @staticmethod  # Il fallback legacy serve durante la migrazione degli hash password preesistenti.
    def _legacy_sha256(password: str) -> str:  # Calcola l'hash SHA-256 legacy per verificare gli account gia salvati.
        return hashlib.sha256(str(password or "").encode("utf-8")).hexdigest()  # Replica esattamente il comportamento precedente.

    def hash_password(self, password: str) -> str:  # Applica Argon2id alle nuove password o alle migrazioni riuscite.
        return self.password_hasher.hash(str(password or ""))  # Restituisce un hash Argon2id con salt casuale e parametri sicuri.

    def verify_password(self, stored_hash: str, password: str) -> tuple[bool, str | None]:  # Verifica la password e propone un eventuale rehash.
        clean_hash = str(stored_hash or "").strip()  # Normalizza l'hash memorizzato per evitare confronti sporchi.
        secret = str(password or "")  # Normalizza la password in input prima della verifica.
        if not clean_hash:  # Se manca l'hash la verifica deve fallire in modo sicuro.
            return False, None  # Non propone alcuna migrazione in assenza di credenziale valida.
        if clean_hash.startswith("$argon2"):  # Riconosce gli hash Argon2id gia moderni.
            try:  # Verifica l'hash Argon2id senza esporre dettagli all'esterno.
                valid = self.password_hasher.verify(clean_hash, secret)  # Controlla se la password coincide con l'hash memorizzato.
            except (VerifyMismatchError, InvalidHashError, Exception):  # Gestisce mismatch, hash malformati o altri errori della libreria.
                return False, None  # Fallisce in modo sicuro senza leak informativi.
            if not valid:  # Se la verifica non e riuscita non si deve continuare.
                return False, None  # Interrompe subito il flusso di autenticazione.
            needs_rehash = self.password_hasher.check_needs_rehash(clean_hash)  # Valuta se i parametri Argon2 vanno aggiornati.
            return True, self.hash_password(secret) if needs_rehash else None  # Propone un nuovo hash solo quando serve davvero.
        legacy_ok = self._legacy_sha256(secret) == clean_hash  # Confronta con lo schema SHA-256 legacy per migrazione controllata.
        if not legacy_ok:  # Se neppure il formato legacy corrisponde la verifica deve fallire.
            return False, None  # Nessuna autenticazione e nessuna migrazione.
        return True, self.hash_password(secret)  # Se il legacy matcha, autentica e restituisce subito il nuovo hash Argon2id.

    def encrypt_text(self, value: str) -> str:  # Cifra un campo testuale applicativo quando la chiave e disponibile.
        clean_value = str(value or "")  # Normalizza il testo da cifrare.
        if not clean_value or self.fernet is None:  # Evita di cifrare stringhe vuote o di usare cifratura senza chiave valida.
            return clean_value  # Restituisce il valore originale quando la cifratura non e attiva.
        token = self.fernet.encrypt(clean_value.encode("utf-8")).decode("utf-8")  # Cifra il testo e lo converte in token ASCII-safe.
        return f"{_TEXT_MAGIC_PREFIX}{token}"  # Aggiunge un prefisso che permette la decifratura trasparente successiva.

    def decrypt_text(self, value: str) -> str:  # Decifra un campo testuale se porta il prefisso previsto.
        clean_value = str(value or "")  # Normalizza il valore letto dallo storage.
        if not clean_value.startswith(_TEXT_MAGIC_PREFIX):  # Se il valore non e cifrato viene restituito cosi com'e.
            return clean_value  # Supporta dati preesistenti o installazioni senza cifratura attiva.
        if self.fernet is None:  # Se manca la chiave non si puo decifrare in modo affidabile.
            return ""  # Restituisce stringa vuota per evitare esposizioni di ciphertext nel layer applicativo.
        token = clean_value[len(_TEXT_MAGIC_PREFIX):]  # Rimuove il prefisso prima della decifratura.
        try:  # Prova a decifrare il token autenticato.
            return self.fernet.decrypt(token.encode("utf-8")).decode("utf-8")  # Restituisce il testo originale in UTF-8.
        except InvalidToken:  # Gestisce token corrotti o chiave errata.
            return ""  # Evita di propagare errori o contenuti illeggibili verso l'utente.

    def encrypt_bytes(self, payload: bytes) -> bytes:  # Cifra i file a riposo se la chiave applicativa e disponibile.
        raw_payload = bytes(payload or b"")  # Normalizza il contenuto come bytes immutabili.
        if not raw_payload or self.fernet is None:  # Se manca il contenuto o la chiave, non cifra.
            return raw_payload  # Mantiene compatibilita con ambienti che non hanno ancora la chiave.
        token = self.fernet.encrypt(raw_payload)  # Cifra il contenuto con autenticazione integrata.
        return _FILE_MAGIC_PREFIX + token  # Preprende una firma applicativa per rilevare facilmente il formato cifrato.

    def decrypt_bytes(self, payload: bytes) -> bytes:  # Decifra un file letto da disco solo se e stato cifrato dal layer applicativo.
        raw_payload = bytes(payload or b"")  # Normalizza il contenuto letto da disco.
        if not raw_payload.startswith(_FILE_MAGIC_PREFIX):  # Se il prefisso non c'e il file e considerato in chiaro legacy.
            return raw_payload  # Supporta retrocompatibilita con file caricati prima della cifratura.
        if self.fernet is None:  # Se il file e cifrato ma la chiave non e disponibile la lettura deve fallire in modo sicuro.
            raise RuntimeError("Chiave di cifratura assente per un file protetto.")  # Blocca la lettura di contenuti cifrati senza chiave.
        token = raw_payload[len(_FILE_MAGIC_PREFIX):]  # Estrae il token cifrato rimuovendo la firma applicativa.
        return self.fernet.decrypt(token)  # Restituisce il contenuto originale autenticato.

    @staticmethod  # La riduzione dei payload di audit non dipende dallo stato dell'istanza.
    def _sanitize_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:  # Rimuove o riduce i campi sensibili dai log di audit.
        raw_metadata = dict(metadata or {})  # Crea una copia mutabile del metadata passato dal chiamante.
        sanitized: dict[str, Any] = {}  # Prepara il contenitore del metadata ridotto.
        for key, value in raw_metadata.items():  # Itera su tutte le chiavi del metadata originario.
            clean_key = str(key or "").strip()  # Normalizza il nome del campo per confronti robusti.
            lowered_key = clean_key.lower()  # Crea una versione lowercase per matching stabile.
            if lowered_key in {"password", "token", "secret", "api_key", "authorization"}:  # Esclude esplicitamente segreti e credenziali.
                continue  # Non registra mai questo tipo di dato nel log.
            if isinstance(value, (bytes, bytearray)):  # Evita di scrivere payload binari direttamente nel log.
                sanitized[clean_key] = {"bytes_length": len(value)}  # Registra solo la lunghezza del contenuto binario.
                continue  # Passa al campo successivo dopo la riduzione.
            text_value = str(value)  # Converte il valore a stringa per serializzazione e sizing.
            sanitized[clean_key] = text_value[:240] if len(text_value) > 240 else text_value  # Tronca i valori lunghi per minimizzare esposizione.
        return sanitized  # Restituisce il metadata bonificato.

    def purge_audit_logs(self) -> None:  # Applica una retention minima ai log locali di audit.
        if not self.audit_log_path.exists():  # Se il file non esiste non c'e nulla da ripulire.
            return  # Termina subito senza errori.
        cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, int(PORTAL_AUDIT_RETENTION_DAYS)))  # Calcola la soglia temporale di retention.
        kept_lines: list[str] = []  # Accumula solo le righe ancora valide.
        for raw_line in self.audit_log_path.read_text(encoding="utf-8").splitlines():  # Legge tutte le righe JSONL del file di audit.
            try:  # Prova a decodificare ogni riga come JSON.
                payload = json.loads(raw_line)  # Deserializza l'evento di audit corrente.
                event_time = datetime.fromisoformat(str(payload.get("timestamp")))  # Converte il timestamp ISO in datetime.
            except Exception:  # Se la riga e corrotta non la mantiene.
                continue  # Scarta la riga non valida per preservare integrita del file.
            if event_time >= cutoff:  # Mantiene solo gli eventi ancora dentro la finestra di retention.
                kept_lines.append(json.dumps(payload, ensure_ascii=True))  # Riscrive l'evento in JSON normalizzato.
        self.audit_log_path.write_text("\n".join(kept_lines) + ("\n" if kept_lines else ""), encoding="utf-8")  # Sovrascrive il file con i soli eventi validi.

    def append_audit_event(self, action: str, actor_user_id: int | None, actor_role: str, outcome: str = "success", subject_type: str = "", subject_id: str = "", ip_address: str = "", metadata: dict[str, Any] | None = None) -> None:  # Registra un evento di audit server-side in formato JSONL.
        self.purge_audit_logs()  # Applica prima la retention per evitare crescita incontrollata del file.
        payload = {  # Costruisce il record completo di audit con chi, cosa e quando.
            "timestamp": self.utc_now(),  # Memorizza il momento esatto dell'evento in UTC.
            "action": str(action or "").strip(),  # Registra l'azione logica eseguita.
            "actor_user_id": int(actor_user_id) if actor_user_id is not None else None,  # Registra l'identita dell'attore se disponibile.
            "actor_role": str(actor_role or "anonymous").strip(),  # Registra il ruolo applicativo associato all'attore.
            "outcome": str(outcome or "success").strip(),  # Registra l'esito per distinguere successi e fallimenti.
            "subject_type": str(subject_type or "").strip(),  # Descrive il tipo di risorsa coinvolta.
            "subject_id": str(subject_id or "").strip(),  # Descrive l'identificatore della risorsa coinvolta.
            "ip_address": str(ip_address or "").strip(),  # Registra l'IP sorgente disponibile lato server.
            "compliance_version": PORTAL_COMPLIANCE_VERSION,  # Collega il log alla versione di compliance attiva.
            "metadata": self._sanitize_metadata(metadata),  # Inserisce solo metadata bonificati e minimizzati.
        }  # Chiude il payload dell'evento pronto per il log.
        with self.audit_log_path.open("a", encoding="utf-8") as handle:  # Apre il file JSONL in append atomico lato processo.
            handle.write(json.dumps(payload, ensure_ascii=True) + "\n")  # Scrive una singola riga JSON valida e delimitata da newline.

    def read_audit_events(self, actor_user_id: int | None = None, actor_role: str | None = None) -> list[dict[str, Any]]:  # Legge i log locali filtrandoli per attore quando necessario.
        self.purge_audit_logs()  # Applica la retention anche in lettura per coerenza.
        if not self.audit_log_path.exists():  # Se non c'e alcun file di log restituisce lista vuota.
            return []  # Evita eccezioni lato export o dashboard.
        if actor_role != "hub" and actor_user_id is None:  # Un utente non Hub senza identita esplicita non deve poter esportare log.
            return []  # Blocca il fallback che esporrebbe eventi non filtrati.
        items: list[dict[str, Any]] = []  # Prepara il contenitore degli eventi filtrati.
        for raw_line in self.audit_log_path.read_text(encoding="utf-8").splitlines():  # Itera su tutte le righe JSONL del file.
            try:  # Prova a decodificare ciascun evento.
                payload = json.loads(raw_line)  # Deserializza la riga corrente.
            except Exception:  # Se una riga e malformata la scarta.
                continue  # Passa all'evento successivo senza bloccare l'export.
            if actor_role != "hub" and actor_user_id is not None:  # Limita la visibilita dei log per utenti non hub.
                if int(payload.get("actor_user_id") or 0) != int(actor_user_id):  # Permette all'utente di vedere solo i propri eventi.
                    continue  # Scarta gli eventi di altri utenti.
            items.append(payload)  # Aggiunge l'evento filtrato all'output.
        return items  # Restituisce tutti gli eventi compatibili con il filtro richiesto.

    def export_audit_csv(self, actor_user_id: int | None = None, actor_role: str | None = None) -> str:  # Esporta i log di audit filtrati in CSV.
        rows = self.read_audit_events(actor_user_id=actor_user_id, actor_role=actor_role)  # Recupera prima gli eventi leggibili dal richiedente.
        buffer = io.StringIO()  # Costruisce un buffer testo in memoria per evitare file temporanei.
        writer = csv.DictWriter(buffer, fieldnames=["timestamp", "action", "actor_user_id", "actor_role", "outcome", "subject_type", "subject_id", "ip_address", "compliance_version", "metadata"])  # Definisce uno schema CSV stabile.
        writer.writeheader()  # Scrive l'intestazione del CSV.
        for row in rows:  # Itera sugli eventi da esportare.
            writer.writerow({**row, "metadata": json.dumps(row.get("metadata", {}), ensure_ascii=True)})  # Serializza il metadata nested come JSON compatto dentro la colonna CSV.
        return buffer.getvalue()  # Restituisce il CSV completo al chiamante.
