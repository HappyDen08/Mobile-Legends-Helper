package app.mlbot

import android.app.Activity
import android.content.Intent
import android.content.SharedPreferences
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.drawable.BitmapDrawable
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.util.Log
import android.view.Gravity
import android.widget.Button
import android.widget.CheckBox
import android.widget.CompoundButton
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Switch
import android.widget.TextView
import java.io.IOException
import kotlin.concurrent.thread
import org.json.JSONException

const val TAG = "mlbot"
const val PREFS = "settings"
const val KEY_SERVER = "server"
const val KEY_LANES = "lanes"
const val KEY_AUTO = "auto"

// The names the server takes in ?lanes=
private val LANES = listOf("Exp", "Mid", "Roam", "Jungle", "Gold")
private const val REQUEST_OVERLAY = 1
private const val REQUEST_CAPTURE = 2

/** The settings screen: server address, preferred lanes and the Start switch. */
class MainActivity : Activity() {
    private lateinit var prefs: SharedPreferences
    private lateinit var server: EditText
    private lateinit var lanes: List<CheckBox>
    private lateinit var auto: CheckBox
    private lateinit var toggle: Switch
    private lateinit var status: TextView
    private val onToggle = CompoundButton.OnCheckedChangeListener { _, on -> if (on) begin() else end() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        server = findViewById(R.id.server)
        toggle = findViewById(R.id.toggle)
        status = findViewById(R.id.status)
        findViewById<Button>(R.id.stats).setOnClickListener { startActivity(Intent(this, StatsActivity::class.java)) }
        findViewById<Button>(R.id.games).setOnClickListener { startActivity(Intent(this, GamesActivity::class.java)) }

        auto = findViewById(R.id.auto)
        auto.isChecked = prefs.getBoolean(KEY_AUTO, false)
        server.setText(prefs.getString(KEY_SERVER, ""))
        val chosen = prefs.getStringSet(KEY_LANES, emptySet())!!
        val list = findViewById<LinearLayout>(R.id.lanes)
        val dp = resources.displayMetrics.density
        // Chips with the game's lane glyph (shipped in the APK, see build.gradle.kts) instead of tick boxes.
        lanes = LANES.map { lane ->
            CheckBox(this).apply {
                text = lane
                isChecked = lane in chosen
                setButtonDrawable(null)
                setBackgroundResource(R.drawable.chip)
                gravity = Gravity.CENTER
                setTextColor(Color.WHITE)
                textSize = 12f
                setPadding(0, (10 * dp).toInt(), 0, (10 * dp).toInt())
                val glyph = assets.open("lanes/${lane.lowercase()}.png").use(BitmapFactory::decodeStream)
                setCompoundDrawablesRelative(null, BitmapDrawable(resources, glyph).apply { setBounds(0, 0, (24 * dp).toInt(), (24 * dp).toInt()) }, null, null)
                compoundDrawablePadding = (4 * dp).toInt()
            }.also {
                list.addView(it, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                    if (lane != LANES.first()) marginStart = (8 * dp).toInt()
                })
            }
        }
    }

    // Not onResume: that one runs after onActivityResult and would switch
    // off a service that has been asked to start but is not created yet.
    override fun onStart() {
        super.onStart()
        setToggle(OverlayService.running)
        // Only the "running" line is kept in step: on Android 11-12 onActivityResult
        // comes before onStart, and its error message must stay.
        val active = getString(R.string.status_running)
        if (OverlayService.running) status.text = active else if (status.text.toString() == active) status.text = ""
        // Opening the app is the way back for a button hidden by a long press.
        if (OverlayService.running) startService(Intent(this, OverlayService::class.java).setAction(OverlayService.ACTION_SHOW))
    }

    // The service reads the settings on every tap, so they are saved whenever the screen is left.
    override fun onPause() {
        super.onPause()
        save()
    }

    private fun save() {
        prefs.edit()
            .putString(KEY_SERVER, server.text.toString().trim().trimEnd('/'))
            .putStringSet(KEY_LANES, lanes.filter { it.isChecked }.map { it.text.toString() }.toSet())
            .putBoolean(KEY_AUTO, auto.isChecked)
            .apply()
    }

    private fun setToggle(on: Boolean) {
        toggle.setOnCheckedChangeListener(null)
        toggle.isChecked = on
        toggle.setOnCheckedChangeListener(onToggle)
    }

    private fun fail(message: String) {
        setToggle(false)
        status.text = message
    }

    /** Start: register when there is no token yet, then the two permissions, then the service. */
    private fun begin() {
        save()
        if (prefs.contains(KEY_TOKEN)) return askOverlay()
        status.setText(R.string.status_registering)
        toggle.isEnabled = false
        val address = prefs.getString(KEY_SERVER, "")!!
        thread {
            val error = register(address)
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                toggle.isEnabled = true
                if (error == null) askOverlay() else fail(error)
            }
        }
    }

    /** Registers the installation and stores its token. Returns what went wrong, in words, or null. */
    private fun register(address: String): String? = try {
        val reply = Api.register(address)
        when (reply.status) {
            201 -> {
                TokenStore.save(prefs, reply.body!!.getString("token"))
                null
            }
            429 -> getString(R.string.error_register_rate)
            else -> getString(R.string.error_server, reply.status)
        }
    } catch (e: IOException) {
        Log.w(TAG, "registration failed", e)
        getString(R.string.error_no_connection)
    } catch (e: JSONException) {
        Log.w(TAG, "registration answered with something else", e)
        getString(R.string.error_answer)
    }

    private fun askOverlay() {
        if (Settings.canDrawOverlays(this)) return askCapture()
        val settings = Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName"))
        startActivityForResult(settings, REQUEST_OVERLAY)
    }

    private fun askCapture() {
        // From Android 14 the dialog also offers a single app: the game alone, without anything else on the screen.
        val consent = getSystemService(MediaProjectionManager::class.java).createScreenCaptureIntent()
        startActivityForResult(consent, REQUEST_CAPTURE)
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        when (requestCode) {
            REQUEST_OVERLAY ->
                if (Settings.canDrawOverlays(this)) askCapture() else fail(getString(R.string.status_overlay_denied))
            REQUEST_CAPTURE ->
                if (resultCode == RESULT_OK && data != null) {
                    val service = Intent(this, OverlayService::class.java)
                        .putExtra(OverlayService.EXTRA_CODE, resultCode)
                        .putExtra(OverlayService.EXTRA_DATA, data)
                    startForegroundService(service)
                    setToggle(true)
                    status.setText(R.string.status_running)
                } else {
                    fail(getString(R.string.status_capture_denied))
                }
        }
    }

    private fun end() {
        stopService(Intent(this, OverlayService::class.java))
        status.text = ""
    }
}
