package com.lekan.book_narrator

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import com.ryanheise.audioservice.AudioServiceActivity

// AudioServiceActivity, not FlutterActivity: it keeps the Flutter engine alive
// in a shared cache so the service and the UI talk to the same isolate. With a
// plain FlutterActivity the notification stops responding as soon as the
// activity is destroyed.
class MainActivity : AudioServiceActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        requestNotificationPermission()
    }

    /**
     * Android 13+ will run the playback foreground service without this but
     * will not SHOW its notification, and that notification is the lock-screen
     * control. Asked for here rather than through a plugin: permission_handler
     * 14 needs a newer Kotlin plugin than this project builds with, and this is
     * the whole of what we wanted from it.
     */
    private fun requestNotificationPermission() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
        val granted = checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED
        if (!granted) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1001)
        }
    }
}
