package org.osiris.android.ime.clipboard

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.io.File
import java.security.KeyStore
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * The rows, in a SQLite file of their own under noBackupFilesDir: private to the app and left out
 * of Android backups. Clip text, counts and app names are sealed; only ids and times are plain.
 */
class SqliteClipRowStore(context: Context) :
    SQLiteOpenHelper(context, File(context.noBackupFilesDir, FILE_NAME).absolutePath, null, 1), ClipRowStore {

    override fun onConfigure(db: SQLiteDatabase) {
        // Overwrite deleted rows instead of leaving them in free pages.
        db.rawQuery("PRAGMA secure_delete = ON", null).use { it.moveToFirst() }
    }

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(CREATE_TABLE)
        db.execSQL(CREATE_INDEX)
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = Unit

    override fun newestFirst(): List<ClipRow> =
        readableDatabase.rawQuery(SELECT_ALL, null).use { c ->
            buildList { while (c.moveToNext()) add(ClipRow(c.getLong(0), c.getLong(1), c.getBlob(2))) }
        }

    override fun insert(lastAtMs: Long, sealed: ByteArray): Long =
        writableDatabase.insertOrThrow(TABLE, null, values(lastAtMs, sealed))

    override fun update(id: Long, lastAtMs: Long, sealed: ByteArray) {
        writableDatabase.update(TABLE, values(lastAtMs, sealed), "id = ?", arrayOf(id.toString()))
    }

    override fun delete(id: Long) {
        writableDatabase.delete(TABLE, "id = ?", arrayOf(id.toString()))
    }

    override fun clear() {
        writableDatabase.delete(TABLE, null, null)
    }

    private fun values(lastAtMs: Long, sealed: ByteArray) = ContentValues(2).apply {
        put("last_at_ms", lastAtMs)
        put("sealed", sealed)
    }

    companion object {
        const val FILE_NAME = "horus_clip_history_v1.db"
        const val TABLE = "clips"
        const val CREATE_TABLE =
            "CREATE TABLE clips (id INTEGER PRIMARY KEY AUTOINCREMENT, last_at_ms INTEGER NOT NULL, sealed BLOB NOT NULL)"
        const val CREATE_INDEX = "CREATE INDEX clips_by_time ON clips (last_at_ms)"
        const val SELECT_ALL = "SELECT id, last_at_ms, sealed FROM clips ORDER BY last_at_ms DESC, id DESC"
    }
}

/**
 * The key that seals the rows: 32 random bytes, stored only after an Android Keystore key has
 * encrypted them. The Keystore key can't be read out of the phone, so a copied database file is
 * useless elsewhere. It is unwrapped once per process, because a Keystore call per row would make
 * opening the history slow.
 */
class ClipDataKey(private val context: Context) {

    private val file get() = File(context.noBackupFilesDir, "horus_clip_history_v1.key")

    /** The key, made on first use. Null when it exists but this phone can't unwrap it any more. */
    fun loadOrCreate(): ByteArray? {
        if (!file.isFile) return create()
        return try {
            val packed = file.readBytes()
            val c = Cipher.getInstance("AES/GCM/NoPadding")
            c.init(Cipher.DECRYPT_MODE, keystoreKey(), GCMParameterSpec(128, packed, 0, IV_BYTES))
            c.doFinal(packed, IV_BYTES, packed.size - IV_BYTES).takeIf { it.size == 32 }
        } catch (_: Exception) {
            null
        }
    }

    /** A new key; anything sealed with the old one is unreadable from here on. */
    fun create(): ByteArray {
        val key = ByteArray(32).also { SecureRandom().nextBytes(it) }
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, keystoreKey())
        val tmp = File(file.path + ".tmp")
        tmp.writeBytes(c.iv + c.doFinal(key))
        check(tmp.renameTo(file)) { "Couldn't save the clip history key." }
        return key
    }

    private fun keystoreKey(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getKey(ALIAS, null) as? SecretKey)?.let { return it }
        val kg = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        kg.init(
            KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build()
        )
        return kg.generateKey()
    }

    private companion object {
        const val ALIAS = "horus_clip_history_v1"
        const val IV_BYTES = 12
    }
}
