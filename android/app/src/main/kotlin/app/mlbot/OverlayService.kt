package app.mlbot

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.SharedPreferences
import android.content.pm.ServiceInfo
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.Image
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.WindowManager
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import java.io.ByteArrayOutputStream
import java.io.IOException
import kotlin.concurrent.thread
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import org.json.JSONException

private const val CHANNEL = "capture"
private const val BUTTON_IDLE = "ML"
private const val BUTTON_BUSY = "…"

// How long the hidden button is given to leave the screen before the frame is taken.
private const val HIDE_MS = 200L

// How long a long press hides the button for.
private const val HIDDEN_MS = 5 * 60_000L

// Auto: how often the screen is looked at, and how often a draft or a scoreboard may be sent.
// The server takes 20 frames a minute and reads one in 2-4 s; a pick lasts about 30 s.
private const val LOOK_MS = 1_000L
private const val DRAFT_GAP_MS = 5_000L
private const val SCOREBOARD_GAP_MS = 20_000L
// The phone's draft test also passes on some match and result screens (blue minimap or banner on
// the left); after this many frames in a row the server did not read, drafts are sent once a minute.
private const val UNREAD_DRAFTS = 3
private const val DRAFT_PAUSE_MS = 60_000L

/**
 * Lives while Start is on: mirrors the screen into memory, shows the
 * floating button and, on a tap, sends the latest frame to the server and
 * shows the answer in a card. With Auto on it also sends a draft and a
 * scoreboard by itself (see look()); otherwise nothing leaves the phone
 * without a tap. Everything but the request itself runs on the main thread.
 */
class OverlayService : Service() {
    private val handler = Handler(Looper.getMainLooper())
    private lateinit var prefs: SharedPreferences
    private lateinit var windows: WindowManager
    private lateinit var button: TextView
    private lateinit var card: ScrollView
    private lateinit var cardText: TextView
    private var projection: MediaProjection? = null
    private var display: VirtualDisplay? = null
    private var reader: ImageReader? = null
    private var latest: Image? = null
    private var busy = false
    private var captured = true
    private val showButton = Runnable { button.visibility = View.VISIBLE }
    private var lastKind: Kind? = null
    private var scoreboardSent = 0L
    private var draftSent = 0L
    private var lastDraft: String? = null
    private val icons = Icons(this)
    @Volatile private var unreadDrafts = 0
    private val looking = object : Runnable {
        override fun run() {
            look()
            handler.postDelayed(this, LOOK_MS)
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        running = true
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        windows = getSystemService(WindowManager::class.java)
        addButton()
        addCard()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_SHOW) {
            handler.removeCallbacks(showButton)
            showButton.run()
            return START_NOT_STICKY
        }
        // Android 14+ takes the projection only from a running foreground service of this type.
        startForeground(1, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
        if (projection == null) {
            // The typed overload is API 33+, minSdk is 30.
            @Suppress("DEPRECATION")
            val consent = intent!!.getParcelableExtra<Intent>(EXTRA_DATA)!!
            projection = getSystemService(MediaProjectionManager::class.java)
                .getMediaProjection(intent.getIntExtra(EXTRA_CODE, 0), consent)!!
                .also { it.registerCallback(object : MediaProjection.Callback() {
                    // The user or the system ended the capture: the button is of no use any more.
                    override fun onStop() = stopSelf()

                    // Android 14+: the size of what is captured, the whole screen or the one app
                    // chosen in the dialog, at the start and whenever it changes, a turn included.
                    // Kept on its side: right after the game is chosen HyperOS reports it upright for a
                    // moment, and a mirror turned upright and back leaves the game drawn small in a corner.
                    override fun onCapturedContentResize(width: Int, height: Int) = fit(max(width, height), min(width, height))

                    // Android 14+: a single app captured and then left shows nothing new.
                    override fun onCapturedContentVisibilityChanged(isVisible: Boolean) {
                        captured = isVisible
                    }
                }, handler) }
            // Lying on its side, as the game does. A single captured app keeps being laid out for the
            // size the mirror was created with, resized or not (Android 16, HyperOS: an upright mirror
            // gave the game shrunk into a strip of it); the whole screen follows a resize.
            screen().let { fit(max(it.width(), it.height()), min(it.width(), it.height())) }
            handler.postDelayed(looking, LOOK_MS)
        }
        return START_NOT_STICKY
    }

    // Before Android 14 nothing reports the size: Start is pressed on an upright screen
    // and the game lies on its side, so the mirror is resized when the screen turns.
    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        if (display != null && Build.VERSION.SDK_INT < 34) screen().let { fit(it.width(), it.height()) }
    }

    private fun screen() = windows.maximumWindowMetrics.bounds

    override fun onDestroy() {
        running = false
        handler.removeCallbacksAndMessages(null)
        windows.removeView(button)
        windows.removeView(card)
        display?.release()
        reader?.close()
        projection?.stop()
        super.onDestroy()
    }

    private fun notification(): Notification {
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(CHANNEL, getString(R.string.app_name), NotificationManager.IMPORTANCE_LOW),
        )
        val settings = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle(getString(R.string.notification_title))
            .setContentIntent(settings)
            .build()
    }

    /**
     * Points the mirror at a reader of the captured content's current size:
     * at the start and after a change. The reader is drained all the time and
     * the newest frame kept: a reader left full goes on holding an old frame.
     */
    @SuppressLint("WrongConstant") // the screen is mirrored as RGBA_8888, which ImageFormat does not list
    private fun fit(width: Int, height: Int) {
        val old = reader
        if (old != null && old.width == width && old.height == height) return

        val fresh = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 3)
        fresh.setOnImageAvailableListener({ source ->
            source.acquireLatestImage()?.let {
                latest?.close()
                latest = it
            }
        }, handler)
        val dpi = resources.displayMetrics.densityDpi
        val mirror = display
        if (mirror == null) {
            display = projection!!.createVirtualDisplay(
                "mlbot", width, height, dpi,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR, fresh.surface, null, null,
            )
        } else {
            // Android 14+ allows one virtual display per consent, so it is resized, not replaced.
            mirror.resize(width, height, dpi)
            mirror.surface = fresh.surface
        }
        // Closing a reader closes its images too.
        latest = null
        old?.close()
        reader = fresh
    }

    // SPLIT_TOUCH: without it Android up to 15 drops a tap on the overlay
    // while another finger is on the game, as a thumb on the joystick is.
    private fun overlay(width: Int, height: Int) = WindowManager.LayoutParams(
        width, height,
        WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_SPLIT_TOUCH,
        PixelFormat.TRANSLUCENT,
    )

    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    @SuppressLint("ClickableViewAccessibility") // the touch listener calls performClick itself
    private fun addButton() {
        val place = overlay(dp(48), dp(48)).apply {
            gravity = Gravity.TOP or Gravity.START
            y = dp(120)
        }
        val slop = ViewConfiguration.get(this).scaledTouchSlop
        button = TextView(this).apply {
            text = BUTTON_IDLE
            gravity = Gravity.CENTER
            setTextColor(Color.WHITE)
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(0xCC1565C0.toInt())
            }
            setOnClickListener { capture() }
            // A drag moves the button, a touch that stays in place is a tap, and a long one hides it.
            setOnTouchListener(object : View.OnTouchListener {
                var downX = 0f
                var downY = 0f
                var fromX = 0
                var fromY = 0
                var maxX = 0
                var maxY = 0
                var dragged = false
                var held = false
                val hide = Runnable {
                    held = true
                    hideButton()
                }

                override fun onTouch(view: View, event: MotionEvent): Boolean {
                    when (event.action) {
                        MotionEvent.ACTION_DOWN -> {
                            held = false
                            handler.postDelayed(hide, ViewConfiguration.getLongPressTimeout().toLong())
                            // The system keeps the window on the screen without changing `place`:
                            // past an edge, or after a rotation, a drag would start with a dead stretch.
                            val screen = windows.maximumWindowMetrics.bounds
                            maxX = screen.width() - view.width
                            maxY = screen.height() - view.height
                            downX = event.rawX
                            downY = event.rawY
                            fromX = place.x.coerceIn(0, maxX)
                            fromY = place.y.coerceIn(0, maxY)
                            dragged = false
                        }
                        MotionEvent.ACTION_MOVE -> {
                            val dx = event.rawX - downX
                            val dy = event.rawY - downY
                            if (dragged || hypot(dx, dy) > slop) {
                                dragged = true
                                handler.removeCallbacks(hide)
                                place.x = (fromX + dx.toInt()).coerceIn(0, maxX)
                                place.y = (fromY + dy.toInt()).coerceIn(0, maxY)
                                windows.updateViewLayout(view, place)
                            }
                        }
                        MotionEvent.ACTION_UP -> {
                            handler.removeCallbacks(hide)
                            if (!dragged && !held) view.performClick()
                        }
                        MotionEvent.ACTION_CANCEL -> handler.removeCallbacks(hide)
                    }
                    return true
                }
            })
        }
        windows.addView(button, place)
    }

    private fun addCard() {
        cardText = TextView(this).apply {
            setTextColor(Color.WHITE)
            textSize = 13f
            setPadding(dp(12), dp(12), dp(12), dp(12))
            setOnClickListener { card.visibility = View.GONE }
        }
        card = ScrollView(this).apply {
            background = GradientDrawable().apply {
                cornerRadius = dp(12).toFloat()
                setColor(0xE6202124.toInt())
            }
            visibility = View.GONE
            addView(cardText)
        }
        val place = overlay(dp(300), WindowManager.LayoutParams.WRAP_CONTENT).apply {
            gravity = Gravity.TOP or Gravity.END
            x = dp(16)
            y = dp(16)
        }
        windows.addView(card, place)
    }

    private fun hideButton() {
        button.visibility = View.GONE
        card.visibility = View.GONE
        handler.postDelayed(showButton, HIDDEN_MS)
        Toast.makeText(this, R.string.button_hidden, Toast.LENGTH_LONG).show()
    }

    private fun show(text: String) {
        // Icons as tall as a line of the card's text.
        cardText.text = icons.inline(text, (cardText.lineHeight * 1.1f).toInt())
        card.scrollTo(0, 0)
        card.visibility = View.VISIBLE
    }

    /**
     * Once a second while Auto is on: a scoreboard is sent each time it is opened, a draft every
     * DRAFT_GAP_MS for as long as it is on the screen. Only the server can tell whose pick it is: it
     * asks the model, and the card opens, when the pick is the user's.
     */
    private fun look() {
        if (!prefs.getBoolean(KEY_AUTO, false) || busy || !captured) return
        val kind = latest?.kind()
        val now = SystemClock.elapsedRealtime()
        val opened = kind != lastKind
        lastKind = kind
        when (kind) {
            Kind.SCOREBOARD -> if (opened && now - scoreboardSent >= SCOREBOARD_GAP_MS) {
                scoreboardSent = now
                capture(auto = true)
            }
            Kind.DRAFT -> if (now - draftSent >= if (unreadDrafts >= UNREAD_DRAFTS) DRAFT_PAUSE_MS else DRAFT_GAP_MS) {
                draftSent = now
                capture(auto = true)
            }
            null -> Unit
        }
    }

    /**
     * One frame without the button and the card in it goes to the server: on a tap, or from look().
     * What look() sends leaves an open card alone and opens one only when there is something new (see ask()).
     */
    private fun capture(auto: Boolean = false) {
        if (busy) return
        if (!captured) return show(getString(R.string.error_not_captured))
        busy = true
        // Before Android 14: does nothing unless a turn of the screen went unnoticed.
        if (Build.VERSION.SDK_INT < 34) screen().let { fit(it.width(), it.height()) }
        if (!auto) card.visibility = View.GONE
        // A button hidden by a long press stays hidden.
        val shown = button.visibility == View.VISIBLE
        if (shown) button.visibility = View.INVISIBLE
        handler.postDelayed({
            val frame = latest?.toBitmap()
            if (shown) button.visibility = View.VISIBLE
            if (frame == null) {
                busy = false
                if (!auto) show(getString(R.string.error_no_frame))
                return@postDelayed
            }
            button.text = BUTTON_BUSY
            thread {
                val answer = ask(frame, auto)
                handler.post {
                    busy = false
                    button.text = BUTTON_IDLE
                    answer?.let(::show)
                }
            }
        }, HIDE_MS)
    }

    /**
     * Sends the frame; returns the answer, or what went wrong, in words. For a frame sent by look()
     * returns null when it brings nothing new: a screen the server did not read, a draft before the
     * user's pick, or the same draft advice again (the server repeats it for every frame of one pick).
     * Blocks: not for the main thread.
     */
    private fun ask(frame: Bitmap, auto: Boolean): String? {
        val token = TokenStore.load(prefs) ?: return getString(R.string.error_unauthorized)
        val jpeg = ByteArrayOutputStream().also { frame.compress(Bitmap.CompressFormat.JPEG, 90, it) }.toByteArray()
        return try {
            val reply = Api.sendFrame(
                prefs.getString(KEY_SERVER, "")!!, token, prefs.getStringSet(KEY_LANES, emptySet())!!, auto, jpeg,
            )
            // The server does not know the token any more: the next Start registers anew.
            if (reply.status == 401) TokenStore.clear(prefs)
            val screen = reply.body?.getString("screen")
            if (!auto || screen == "unknown") java.io.File(getExternalFilesDir(null), "frame_${System.currentTimeMillis()}.jpg").writeBytes(jpeg) // TEMP diagnostic, remove after
            if (auto) unreadDrafts = if (screen == "unknown") unreadDrafts + 1 else 0
            when {
                !auto || screen == null || screen == "scoreboard" -> describe(this, reply)
                screen != "draft" || !reply.body!!.getJSONObject("result").has("recommended_hero") -> null
                else -> describe(this, reply).takeIf { it != lastDraft }?.also { lastDraft = it }
            }
        } catch (e: IOException) {
            Log.w(TAG, "frame not sent", e)
            getString(R.string.error_no_connection)
        } catch (e: JSONException) {
            Log.w(TAG, "frame answered with something else", e)
            getString(R.string.error_answer)
        }
    }

    companion object {
        const val EXTRA_CODE = "code"
        const val EXTRA_DATA = "data"
        const val ACTION_SHOW = "app.mlbot.SHOW_BUTTON"

        /** Whether the service is alive, for the Start switch. */
        var running = false
            private set
    }
}

/** A copy of the frame. Rows of the buffer may be longer than the picture; the padding is cut off. */
private fun Image.toBitmap(): Bitmap {
    val plane = planes[0]
    val padded = Bitmap.createBitmap(plane.rowStride / plane.pixelStride, height, Bitmap.Config.ARGB_8888)
    // The copy moves the buffer's position; rewound, the same frame can be taken twice.
    padded.copyPixelsFromBuffer(plane.buffer.rewind())
    return if (padded.width == width) padded else Bitmap.createBitmap(padded, 0, 0, width, height)
}
