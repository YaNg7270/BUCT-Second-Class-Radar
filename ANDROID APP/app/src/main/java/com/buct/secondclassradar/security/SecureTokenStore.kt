package com.buct.secondclassradar.security

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

class SecureTokenStore(context: Context) {
    private val preferences = context.getSharedPreferences("radar_secure", Context.MODE_PRIVATE)
    private val tokenLock = Any()
    @Volatile private var tokenLoaded = false
    @Volatile private var cachedToken: String? = null

    fun getToken(): String? {
        if (tokenLoaded) return cachedToken
        return synchronized(tokenLock) {
            if (!tokenLoaded) {
                cachedToken = decryptStoredToken()
                tokenLoaded = true
            }
            cachedToken
        }
    }

    fun saveToken(token: String) {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val value = listOf(
            Base64.encodeToString(cipher.iv, Base64.NO_WRAP),
            Base64.encodeToString(cipher.doFinal(token.toByteArray(Charsets.UTF_8)), Base64.NO_WRAP),
        ).joinToString(":")
        preferences.edit().putString(KEY_TOKEN, value).apply()
        cachedToken = token
        tokenLoaded = true
    }

    fun clear() {
        preferences.edit().remove(KEY_TOKEN).apply()
        cachedToken = null
        tokenLoaded = true
    }

    fun getOrCreateDeviceId(): String {
        return preferences.getString(KEY_DEVICE_ID, null)
            ?: java.util.UUID.randomUUID().toString().also {
                preferences.edit().putString(KEY_DEVICE_ID, it).apply()
            }
    }

    private fun getOrCreateKey(): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (keyStore.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE).run {
            init(
                KeyGenParameterSpec.Builder(
                    KEY_ALIAS,
                    KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
                ).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .build(),
            )
            generateKey()
        }
    }

    private fun decryptStoredToken(): String? {
        val encrypted = preferences.getString(KEY_TOKEN, null) ?: return null
        return runCatching {
            val parts = encrypted.split(':', limit = 2)
            require(parts.size == 2)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(
                Cipher.DECRYPT_MODE,
                getOrCreateKey(),
                GCMParameterSpec(128, Base64.decode(parts[0], Base64.NO_WRAP)),
            )
            String(cipher.doFinal(Base64.decode(parts[1], Base64.NO_WRAP)), Charsets.UTF_8)
        }.getOrNull()
    }

    companion object {
        private const val ANDROID_KEYSTORE = "AndroidKeyStore"
        private const val KEY_ALIAS = "buct_radar_device_token"
        private const val KEY_TOKEN = "device_token"
        private const val KEY_DEVICE_ID = "device_id"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
    }
}
