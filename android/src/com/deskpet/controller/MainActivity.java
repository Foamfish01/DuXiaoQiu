package com.deskpet.controller;

import android.Manifest;
import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattDescriptor;
import android.bluetooth.BluetoothGattService;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanFilter;
import android.bluetooth.le.ScanResult;
import android.bluetooth.le.ScanSettings;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Canvas;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Shader;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.Toast;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

/**
 * 桌宠遥控 · 安卓版
 * 通过 BLE(Nordic UART Service) 直连磁悬浮球桌宠 DeskPet。
 * 同一时间只能有一个设备连接球：手机连上后，电脑网页会断开（反之亦然）。
 */
public class MainActivity extends Activity {

    // ---------- BLE NUS UUID（与固件一致） ----------
    private static final UUID NUS_SVC = UUID.fromString("6e400001-b5a3-f393-e0a9-e50e24dcca9e");
    private static final UUID NUS_RX  = UUID.fromString("6e400002-b5a3-f393-e0a9-e50e24dcca9e");
    private static final UUID NUS_TX  = UUID.fromString("6e400003-b5a3-f393-e0a9-e50e24dcca9e");
    private static final UUID CCCD    = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb");

    // ---------- 颜色 ----------
    private static final int C_BG=0xfffafafa, C_CARD=0x92ffffff, C_CARD2=0xbaffffff,
            C_LINE=0xbaffffff, C_TXT=0xff202335, C_SUB=0xff65697c, C_ACCENT=0xff6152bc,
            C_SELECTED=0xff887bde, C_OK=0xff167251;
    private static final int REQ_PERM = 1001;
    private static final int REQ_ENABLE_BT = 1002;
    private static final int REQ_NOTIF = 1003;
    private static final String NOTIFY_CHANNEL = "deskpet_remind";

    // ---------- 状态 ----------
    private BluetoothAdapter btAdapter;
    private BluetoothLeScanner scanner;
    private volatile BluetoothGatt gatt;
    private BluetoothGattCharacteristic rxChar;
    private boolean scanning = false;
    private boolean connected = false;
    private BluetoothDevice lastDev = null;
    private int connAttempts = 0;
    private boolean servicesOk = false;
    private int gazeX = 0, gazeY = 0;
    private String curExpr = "neutral";
    private boolean eyesOnlyUi = false, fishOn = false;
    private int brightVal = 100;
    private SeekBar brightSeek;
    private TextView tvBrightVal;
    private final Runnable brightSendRun = new Runnable() {
        public void run() { send("BRIGHT:" + brightVal); }
    };
    private int remGen = 0;

    private static final String[] EXPRS    = {"happy","sad","angry","surprised","love","sleep","neutral","blink","stretch","drink","fish"};
    private static final String[] EXPR_CN  = {"开心","难过","生气","惊讶","爱心","睡觉","待机","眨眼","伸懒腰","喝水","鱼缸"};

    // 健康提醒（手机端本地计时，到点：球上做表情 + 系统通知 + 震动）
    private static class Reminder {
        final String kind, name, desc;
        final int[] presets;
        int interval, presetIdx;
        boolean enabled = false;
        long nextAt = 0;
        TextView tvCount;
        Button btnToggle, btnInterval, btnNow;
        Reminder(String kind, String name, String desc, int def, int[] presets) {
            this.kind = kind; this.name = name; this.desc = desc;
            this.interval = def; this.presets = presets;
            for (int i = 0; i < presets.length; i++) if (presets[i] == def) presetIdx = i;
        }
    }
    private final Reminder[] reminders = new Reminder[]{
        new Reminder("sit", "久坐提醒", "站起来活动一下", 45, new int[]{30, 45, 60, 90}),
        new Reminder("water", "喝水提醒", "喝口水润润嗓子", 60, new int[]{30, 45, 60, 120})
    };
    private final Runnable remTick = new Runnable() {
        public void run() {
            tickDesk();
            tickReminders();
            ui.postDelayed(this, 1000);
        }
    };

    // ---------- UI ----------
    private final Handler ui = new Handler(Looper.getMainLooper());
    private TextView tvStatusText, tvDev, tvHint, tvCurExpr, tvLog;
    private Button btnConnect;
    private FaceView faceView;
    private final List<Button> exprButtons = new ArrayList<Button>();

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setTitle("笃小球");
        buildUi();
        initNotifyChannel();
        initBt();
        if (!hasBtPermissions()) {
            requestBtPermissions();
        } else {
            startScanFlow();
        }
        ui.postDelayed(remTick, 500);
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        ui.removeCallbacks(remTick);
        ui.removeCallbacks(brightSendRun);
        disconnect();
        ui.removeCallbacksAndMessages(null);
    }

    // ============================================================
    //  UI 构建（纯代码，不依赖 XML layout）
    // ============================================================
    private final LinearLayout[] pages = new LinearLayout[5];
    private final Button[] tabs = new Button[5];
    private final java.util.Map<String, Bitmap> bitmaps = new java.util.HashMap<>();
    private ScrollView scroll;
    private Button fishButton;

    private Bitmap asset(String name) {
        Bitmap image = bitmaps.get(name);
        if (image != null) return image;
        try (java.io.InputStream input = getAssets().open("art/" + name + ".png")) {
            image = BitmapFactory.decodeStream(input);
            bitmaps.put(name, image);
            return image;
        } catch (java.io.IOException e) { throw new IllegalStateException(name, e); }
    }

    private LinearLayout row() {
        LinearLayout layout = new LinearLayout(this);
        layout.setGravity(Gravity.CENTER_VERTICAL);
        layout.setOrientation(LinearLayout.HORIZONTAL);
        return layout;
    }

    private TextView label(String value, int size, int color) {
        TextView label = new TextView(this);
        label.setText(value);
        label.setTextSize(size);
        label.setTextColor(color);
        label.setLineSpacing(0, 1.16f);
        return label;
    }

    // Negative pose numbers select the two temporary non-verbal actions.
    private static final String[] TRICK_NAMES={"打招呼","摸摸头","逗一逗","打个盹"};
    private static final int[][][] TRICKS={
        {{-2,1000},{7,430},{0,1200},{4,1600}},
        {{3,720},{7,650},{4,1900},{0,1100}},
        {{-2,950},{-1,2200},{3,970},{2,800},{7,380},{0,1400}},
        {{7,700},{5,3000},{8,1450},{9,1500},{0,1200}}
    };
    private final Button[] trickButtons=new Button[TRICKS.length];
    private int trickIndex=-1, poseIndex, trickPose;
    private long poseAt;
    private final Runnable nextPose=this::advanceTrick;
    private void showTricks(LinearLayout card){
        LinearLayout row=row();
        row.setPadding(0,dp(12),0,0);
        for(int i=0;i<TRICKS.length;i++){
            final int id=i;
            Button b=trickButtons[i]=button(TRICK_NAMES[i],true);
            b.setPadding(0,dp(10),0,dp(10));
            b.setTextSize(12);
            b.setTextColor(C_ACCENT);
            b.setOnClickListener(v->{
                boolean cancel=trickIndex==id;
                stopTrick();
                if(cancel)return;
                if(!connected){switchPage(3);return;}
                if(!deskReady||quiet||phase==1){toast("请在连接新版桌宠、退出安静和专注后再试");return;}
                trickIndex=id;
                poseIndex=0;
                b.setText("停止");
                advanceTrick();
            });
            row.addView(b,rowWeight());
        }
        card.addView(row,matchWrap());
    }
    private void advanceTrick(){
        if(trickIndex<0)return;
        if(!connected||quiet||phase==1||poseIndex>=TRICKS[trickIndex].length){
            stopTrick();
            return;
        }
        int[] step=TRICKS[trickIndex][poseIndex++];
        trickPose=step[0];
        poseAt=android.os.SystemClock.uptimeMillis();
        send(trickPose==-2?"ACT:L":trickPose==-1?"ACT:T":"ACT:S:"+EXPRS[trickPose]);
        updateTimerText();
        faceView.invalidate();
        ui.postDelayed(nextPose,step[1]);
    }
    private void stopTrick(){
        if(trickIndex<0)return;
        ui.removeCallbacks(nextPose);
        trickButtons[trickIndex].setText(TRICK_NAMES[trickIndex]);
        trickIndex=-1;
        if(connected)send("ACT:OFF");
        updateTimerText();
        faceView.invalidate();
    }
    @Override protected void onPause(){
        stopTrick();
        super.onPause();
    }

    private void switchPage(int selected) {
        if(selected!=0)stopTrick();
        for (int i = 0; i < pages.length; i++) {
            pages[i].setVisibility(i == selected ? View.VISIBLE : View.GONE);
            tabs[i].setSelected(i == selected);
            tabs[i].setTextColor(i == selected ? C_TXT : C_SUB);
            tabs[i].setBackground(shape(i == selected ? Color.WHITE : 0, 0));
            tabs[i].setElevation(i == selected ? dp(2) : 0);
        }
        scroll.scrollTo(0,0);
    }

    private void buildUi() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackground(new GradientDrawable(GradientDrawable.Orientation.TL_BR,
                new int[]{0xfffafafa, 0xffe5e4f7, 0xfff8ece6}));
        getWindow().setStatusBarColor(Build.VERSION.SDK_INT >= 23 ? 0xfffafafa : C_TXT);
        getWindow().setNavigationBarColor(Build.VERSION.SDK_INT >= 26 ? 0xfff8ece6 : C_TXT);
        int flags = Build.VERSION.SDK_INT >= 23 ? View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR : 0;
        if (Build.VERSION.SDK_INT >= 26) flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        getWindow().getDecorView().setSystemUiVisibility(flags);
        root.setPadding(dp(16),dp(10),dp(16),0);
        setContentView(root);

        LinearLayout head = row();
        TextView title = label("笃小球",23,C_TXT);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        head.addView(title,rowWeight());
        tvStatusText = label("未连接",13,C_SUB);
        tvStatusText.setPadding(dp(16),dp(10),dp(16),dp(10));
        tvStatusText.setBackground(shape(C_CARD,Color.WHITE));
        tvStatusText.setOnClickListener(v -> switchPage(3));
        head.addView(tvStatusText,wrap());
        head.setPadding(0,0,0,dp(13));
        root.addView(head,matchWrap());

        LinearLayout nav = row();
        nav.setBackground(shape(C_CARD,Color.WHITE));
        nav.setPadding(dp(3),dp(4),dp(3),dp(4));
        String[] names = {"表情","视线","提醒","设备","专注"};
        for(int i:new int[]{0,4,1,2,3}){
            final int page = i;
            tabs[i] = button(names[i],true);
            tabs[i].setMinHeight(dp(42));
            tabs[i].setOnClickListener(v -> switchPage(page));
            nav.addView(tabs[i],rowWeight());
        }
        root.addView(nav,matchWrap());
        scroll = new ScrollView(this);
        scroll.setVerticalScrollBarEnabled(false);
        root.addView(scroll,new LinearLayout.LayoutParams(-1,0,1f));
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(0,dp(12),0,dp(22));
        scroll.addView(col,new ScrollView.LayoutParams(-1,-2));

        faceView = new FaceView(this);
        int size = Math.max(156,Math.min(226,(int)(getResources().getDisplayMetrics().heightPixels /
                getResources().getDisplayMetrics().density * .25f)));
        LinearLayout.LayoutParams fp = new LinearLayout.LayoutParams(dp(size),dp(size));
        fp.gravity=Gravity.CENTER;
        col.addView(faceView,fp);
        tvCurExpr = label("待机",18,C_TXT);
        tvCurExpr.setTypeface(Typeface.DEFAULT_BOLD);
        tvCurExpr.setGravity(Gravity.CENTER);
        tvCurExpr.setPadding(0,dp(4),0,dp(14));
        col.addView(tvCurExpr,matchWrap());

        LinearLayout brightness=row();
        brightness.setBackground(shape(C_CARD,Color.WHITE));
        brightness.setPadding(dp(17),dp(3),dp(17),dp(3));
        brightness.addView(label("亮度",13,C_SUB),wrap());
        tvBrightVal=label("100%",13,C_TXT);
        tvBrightVal.setMinWidth(dp(42));
        tvBrightVal.setGravity(Gravity.END);
        brightSeek=new SeekBar(this);
        brightSeek.setMax(100);
        brightSeek.setProgress(100);
        brightSeek.setProgressTintList(android.content.res.ColorStateList.valueOf(C_ACCENT));
        brightSeek.setThumbTintList(android.content.res.ColorStateList.valueOf(Color.WHITE));
        brightSeek.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener(){
            public void onProgressChanged(SeekBar sb,int progress,boolean user) {
                brightVal = Math.max(5,progress);
                tvBrightVal.setText(brightVal+"%");
                faceView.invalidate();
                if(user){
                    ui.removeCallbacks(brightSendRun);
                    ui.postDelayed(brightSendRun,65);
                }
            }
            public void onStartTrackingTouch(SeekBar sb){}
            public void onStopTrackingTouch(SeekBar sb){
                sb.setProgress(brightVal);
                ui.removeCallbacks(brightSendRun);
                send("BRIGHT:"+brightVal);
            }
        });
        brightness.addView(brightSeek,new LinearLayout.LayoutParams(0,dp(44),1f));
        brightness.addView(tvBrightVal,wrap());
        quietButton=button("安静熄屏",true);
        quietButton.setTextSize(12);
        quietButton.setOnClickListener(v->send("DESK:QUIET:"+(quiet?0:1)));
        brightness.addView(quietButton,wrap());
        col.addView(brightness,matchWrap());
        for(int i=0;i<pages.length;i++) {
            pages[i] = card();
            col.addView(pages[i]);
        }

        LinearLayout exprCard=pages[0],padCard=pages[1],remCard=pages[2],connCard=pages[3];
        LinearLayout topRow = row();
        topRow.addView(section("表情"),rowWeight());
        Button next = button("下一个",true);
        next.setTextColor(C_ACCENT);
        next.setBackgroundColor(Color.TRANSPARENT);
        next.setOnClickListener(v -> {
            if (!connected) { switchPage(3); return; }
            remGen++;
            if(eyesOnlyUi) send("EYESONLY:0");
            send("NEXT");
        });
        topRow.addView(next,wrap());
        exprCard.addView(topRow,matchWrap());
        for (int y=0;y<2;y++){
            LinearLayout buttons=row();
            for(int x=0;x<5;x++){
                final int i=y*5+x;
                Button b=button(EXPR_CN[i],true);
                b.setTextSize(12);
                b.setPadding(0,dp(9),0,dp(7));
                b.setOnClickListener(v->setExpr(i));
                int side=Math.min(dp(42),Math.max(dp(26),(getResources().getDisplayMetrics().widthPixels-dp(100))/5));
                android.graphics.drawable.BitmapDrawable icon=new android.graphics.drawable.BitmapDrawable(
                        getResources(),roundIcon(asset(EXPRS[i]),side));
                icon.setBounds(0,0,side,side);
                b.setCompoundDrawables(null,icon,null,null);
                b.setCompoundDrawablePadding(dp(5));
                buttons.addView(b,new LinearLayout.LayoutParams(0,-2,1f));
                exprButtons.add(b);
            }
            exprCard.addView(buttons,matchWrap());
        }
        showTricks(exprCard);
        LinearLayout modes=row();
        modes.setPadding(0,dp(13),0,0);
        btnEyesRef=button("纯眼睛模式",true);
        btnEyesRef.setOnClickListener(v->{
            if(!connected){switchPage(3);return;}
            remGen++;
            send("EYESONLY:"+(eyesOnlyUi?0:1));
        });
        fishButton=button("鱼缸",true);
        fishButton.setOnClickListener(v->{
            if(!connected){switchPage(3);return;}
            remGen++;
            send(fishOn?"MODE:face":"MODE:fish");
        });
        modes.addView(btnEyesRef,rowWeight());
        modes.addView(fishButton,rowWeight());
        exprCard.addView(modes,matchWrap());

        padCard.addView(section("视线"),matchWrap());
        padCard.addView(label("拖动摇杆控制视线，松手回正。",13,C_SUB),matchWrap());
        PadView pad = new PadView(this);
        LinearLayout.LayoutParams pp = new LinearLayout.LayoutParams(dp(180),dp(180));
        pp.gravity=Gravity.CENTER;
        padCard.addView(pad,pp);
        LinearLayout actions=row();
        Button circle=button("转圈",true),center=button("回正",true);
        circle.setOnClickListener(v->send("GAZE:CIRCLE"));
        center.setOnClickListener(v->setGaze(0,0));
        actions.addView(circle,rowWeight());
        actions.addView(center,rowWeight());
        padCard.addView(actions,matchWrap());

        connCard.addView(section("蓝牙连接"));
        tvDev=label("设备　DeskPet",14,C_TXT);
        connCard.addView(tvDev,matchWrap());
        tvHint=label("只能同时连接一台设备。电脑正在使用时，请先在网页点「断开并让给手机」。",13,C_SUB);
        tvHint.setPadding(0,dp(10),0,dp(14));
        connCard.addView(tvHint,matchWrap());
        btnConnect=button("扫描连接桌宠",false);
        btnConnect.setOnClickListener(v->{if(connected)disconnect();else startScanFlow();});
        connCard.addView(btnConnect,matchWrap());
        tvLog=label("",12,C_SUB);
        tvLog.setPadding(0,dp(16),0,dp(8));
        connCard.addView(tvLog,matchWrap());

        remCard.addView(section("健康提醒"));
        remCard.addView(label("提醒时显示 15 秒表情，并发送通知和振动。计时需要保持应用运行。",13,C_SUB),matchWrap());
        android.content.SharedPreferences prefs=getSharedPreferences("reminders",MODE_PRIVATE);
        for (final Reminder rm : reminders) {
            rm.presetIdx=Math.max(0,Math.min(rm.presets.length-1,prefs.getInt(rm.kind+"Interval",rm.presetIdx)));
            rm.interval=rm.presets[rm.presetIdx];
            rm.enabled=prefs.getBoolean(rm.kind+"Enabled",false);
            rm.nextAt=System.currentTimeMillis()+rm.interval*60000L;
            LinearLayout box = new LinearLayout(this);
            box.setOrientation(LinearLayout.VERTICAL);
            box.setBackground(shape(C_CARD2, C_LINE));
            box.setPadding(dp(12), dp(10), dp(12), dp(10));
            LinearLayout.LayoutParams lp = matchWrap();
            lp.topMargin = dp(10);
            box.setLayoutParams(lp);

            LinearLayout top = new LinearLayout(this);
            top.setOrientation(LinearLayout.HORIZONTAL);
            top.setGravity(Gravity.CENTER_VERTICAL);
            TextView nm = new TextView(this);
            nm.setText(rm.name);
            nm.setTextSize(13);
            nm.setTextColor(C_TXT);
            top.addView(nm, rowWeight());
            rm.tvCount = new TextView(this);
            rm.tvCount.setText("未开启");
            rm.tvCount.setTextSize(12);
            rm.tvCount.setTextColor(C_SUB);
            top.addView(rm.tvCount, wrap());
            box.addView(top, matchWrap());

            LinearLayout ops = new LinearLayout(this);
            ops.setOrientation(LinearLayout.HORIZONTAL);
            ops.setPadding(0, dp(8), 0, 0);
            rm.btnToggle = button("开启", true);
            rm.btnInterval = button("每 " + rm.interval + " 分", true);
            rm.btnNow = button("立即提醒", true);
            rm.btnToggle.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    rm.enabled = !rm.enabled;
                    prefs.edit().putBoolean(rm.kind+"Enabled",rm.enabled).apply();
                    if (rm.enabled && Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)!=PackageManager.PERMISSION_GRANTED)
                        requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIF);
                    if (rm.enabled) rm.nextAt = System.currentTimeMillis() + rm.interval * 60000L;
                    refreshReminderUi(rm);
                    toast(rm.enabled ? ("已开启" + rm.name) : ("已关闭" + rm.name));
                }
            });
            rm.btnInterval.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    rm.presetIdx = (rm.presetIdx + 1) % rm.presets.length;
                    rm.interval = rm.presets[rm.presetIdx];
                    prefs.edit().putInt(rm.kind+"Interval",rm.presetIdx).apply();
                    if (rm.enabled) rm.nextAt = System.currentTimeMillis() + rm.interval * 60000L;
                    refreshReminderUi(rm);
                }
            });
            rm.btnNow.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) { triggerReminder(rm); }
            });
            ops.addView(rm.btnToggle, rowWeight());
            ops.addView(rm.btnInterval, rowWeight());
            ops.addView(rm.btnNow, rowWeight());
            box.addView(ops, matchWrap());
            Button later=button("延后 10 分钟",true);
            later.setOnClickListener(v->{
                if(!rm.enabled){toast("请先开启提醒");return;}
                rm.nextAt=Math.max(System.currentTimeMillis(),rm.nextAt)+600000L;
                tickReminders();
            });
            LinearLayout.LayoutParams laterParams=matchWrap();
            laterParams.topMargin=dp(8);
            LinearLayout extra=row();
            extra.addView(later,rowWeight());
            Button done=button("sit".equals(rm.kind)?"已活动":"已喝水",true);
            done.setOnClickListener(v->{
                if(!rm.enabled){toast("请先开启提醒");return;}
                rm.nextAt=System.currentTimeMillis()+rm.interval*60000L;
                tickReminders();
                toast("从现在重新计时");
            });
            extra.addView(done,rowWeight());
            box.addView(extra,laterParams);
            remCard.addView(box, lp);
            refreshReminderUi(rm);
        }
        buildDeskPage(pages[4],remCard,connCard);
        updateExprHighlight();
        switchPage(0);
    }

    // 共用同一只球的时间和专注进度。手机只对两次状态回报之间的秒数插值。
    private boolean deskReady, quiet, clockOn, motionOn, hasMotion, paused, lifeOn=true;
    private int phase, secondsLeft, totalSecs, clockSec, workMin=25, breakMin=5;
    private int fromMinute=-1, toMinute=-1, focusCount, focusSecs, hits, gravity;
    private long snapshotAt, lastDeskPoll, lastClockSync;
    private Button quietButton, clockButton, startButton, pauseButton, skipButton, stopButton;
    private Button nightButton, disableNight, movement, durationButton, lifeButton;
    private TextView timerStat, largeTime, dialInfo, nightText;
    private LinearLayout presets, timerControls;
    private static String timePair(int n) {
        return String.format(java.util.Locale.US,"%02d:%02d",n/60,n%60);
    }
    private void syncTime() {
        java.util.Calendar c=java.util.Calendar.getInstance();
        int seconds=c.get(java.util.Calendar.HOUR_OF_DAY)*3600+c.get(java.util.Calendar.MINUTE)*60+c.get(java.util.Calendar.SECOND);
        send("DESK:TIME:"+seconds);
        lastClockSync=android.os.SystemClock.elapsedRealtime();
        lastDeskPoll=lastClockSync;
    }
    private void readDesk(String msg) {
        java.util.HashMap<String,Integer> data=new java.util.HashMap<>();
        try {
            for(String pair:msg.substring(8).split(",")){
                String[] kv=pair.split("=");
                if(kv.length==2)data.put(kv[0],Integer.parseInt(kv[1]));
            }
            for(String k:"p left full pause rest tod clock quiet a b done sec imu move mg hits shake".split(" "))
                if(!data.containsKey(k))return;
            if(data.get("p")<0||data.get("p")>2||data.get("left")<0||data.get("left")>5940)return;
        } catch(RuntimeException e){return;}
        phase=data.get("p"); secondsLeft=data.get("left"); totalSecs=data.get("full");
        paused=data.get("pause")==1; clockSec=data.get("tod");
        clockOn=data.get("clock")==1; quiet=data.get("quiet")==1;
        fromMinute=data.get("a"); toMinute=data.get("b");
        focusCount=data.get("done"); focusSecs=data.get("sec");
        hasMotion=data.get("imu")==1; motionOn=data.get("move")==1;
        gravity=data.get("mg"); hits=data.get("hits");
        snapshotAt=android.os.SystemClock.elapsedRealtime();
        deskReady=true;
        if(quiet||phase==1)stopTrick();
        refreshDesk();
        faceView.invalidate();
    }
    private int ageSec(){
        return (int)Math.max(0,(android.os.SystemClock.elapsedRealtime()-snapshotAt)/1000);
    }
    private int timeLeft(){
        return Math.max(0,secondsLeft-(paused?0:ageSec()));
    }
    private int localDay(){
        return (Math.max(0,clockSec)+ageSec())%86400;
    }
    private void tickDesk(){
        if(!connected||!deskReady)return;
        long now=android.os.SystemClock.elapsedRealtime();
        if(!writing&&pending.isEmpty()){
            if(now-lastClockSync>=900000)syncTime();
            else if(now-lastDeskPoll>=(phase!=0&&timeLeft()==0?900:hasWindowFocus()?2500:12000)){
                send("DESK");lastDeskPoll=now;
            }
        }
        if(phase!=0||clockOn) {
            updateTimerText();
            faceView.invalidate();
        }
    }
    private void updateTimerText(){
        if(largeTime==null)return;
        if(phase==0)largeTime.setText(timePair(workMin*60));
        else largeTime.setText(timePair(timeLeft()));
        String phaseText=phase==1?"专注":"休息";
        dialInfo.setText(!deskReady?"连接新版桌宠即可同步计时":phase!=0?
                phaseText+(paused?"已暂停":"中")+"  ·  断开蓝牙后继续计时":
                "专注 "+workMin+" 分钟  ·  休息 "+breakMin+" 分钟");
        if(deskReady&&quiet)tvCurExpr.setText("安静熄屏");
        else if(trickIndex>=0)tvCurExpr.setText(TRICK_NAMES[trickIndex]);
        else if(deskReady&&phase!=0)tvCurExpr.setText(phaseText+(paused?"已暂停":"中"));
        else if(deskReady&&clockOn)tvCurExpr.setText("时钟表盘");
        else tvCurExpr.setText(eyesOnlyUi?"纯眼睛":EXPR_CN[faceView.mood]);
    }
    private void refreshDesk(){
        if(largeTime==null)return;
        boolean active=phase!=0 && deskReady;
        updateTimerText();
        for(Button b:new Button[]{quietButton,startButton,clockButton,nightButton,disableNight,movement,pauseButton,skipButton,stopButton,lifeButton})
            b.setEnabled(deskReady&&connected);
        presets.setVisibility(active?View.GONE:View.VISIBLE);
        startButton.setVisibility(active?View.GONE:View.VISIBLE);
        durationButton.setVisibility(active?View.GONE:View.VISIBLE);
        timerControls.setVisibility(active?View.VISIBLE:View.GONE);
        pauseButton.setText(paused?"继续":"暂停");
        skipButton.setVisibility(phase==1?View.VISIBLE:View.GONE);
        quietButton.setText(quiet?"唤醒屏幕":"安静熄屏");
        clockButton.setText(clockOn?"关闭时钟表盘":"空闲时显示时钟");
        timerStat.setText(deskReady?"今日开机以来   "+focusCount+" 轮  ·  "+focusSecs/60+" 分钟":"未同步");
        nightText.setText(!deskReady?"连接后可设置夜间安静":fromMinute<0?"夜间安静未开启":
                "安静时段   "+timePair(fromMinute)+" 至 "+(fromMinute>toMinute?"次日 ":"")+timePair(toMinute));
        disableNight.setVisibility(fromMinute<0?View.GONE:View.VISIBLE);
        movement.setVisibility(hasMotion?View.VISIBLE:View.GONE);
        movement.setEnabled(hasMotion&&deskReady&&lifeOn);
        movement.setText("晃动回应 "+(motionOn?"开":"关")+"  ·  "+String.format(java.util.Locale.US,"%.2f g",gravity/1000f)+"  ·  "+hits+" 次");
        lifeButton.setText(lifeOn?"自然动作已开启":"自然动作已关闭");
    }
    private void selectMinutes(){
        android.widget.NumberPicker fg=new android.widget.NumberPicker(this);
        android.widget.NumberPicker bg=new android.widget.NumberPicker(this);
        fg.setMinValue(1);fg.setMaxValue(99);fg.setValue(workMin);
        bg.setMinValue(0);bg.setMaxValue(60);bg.setValue(breakMin);
        LinearLayout picker=row();
        picker.setPadding(dp(18),dp(12),dp(18),dp(5));
        picker.addView(label("专注",14,C_SUB),wrap());picker.addView(fg,rowWeight());
        picker.addView(label("休息",14,C_SUB),wrap());picker.addView(bg,rowWeight());
        new android.app.AlertDialog.Builder(this).setTitle("时长（分钟）").setView(picker)
          .setPositiveButton("应用",(dialog,which)->{
              fg.clearFocus();bg.clearFocus();workMin=fg.getValue();breakMin=bg.getValue();refreshDesk();
          }).setNegativeButton("取消",null).show();
    }
    private void selectNight(final int from) {
        int initial=from<0?(fromMinute<0?1380:fromMinute):(toMinute<0?420:toMinute);
        android.app.TimePickerDialog picker=new android.app.TimePickerDialog(this,(view,hour,min)->{
            int minutes=hour*60+min;
            if(from<0)selectNight(minutes);
            else if(from==minutes)toast("开始和结束时间要不同");
            else send("DESK:NIGHT:"+from+":"+minutes);
        },initial/60,initial%60,true);
        picker.setTitle(from<0?"开始安静":"恢复显示");
        picker.show();
    }
    private void buildDeskPage(LinearLayout focus,LinearLayout care,LinearLayout device){
        focus.addView(section("专注"));
        dialInfo=label("",14,C_SUB);dialInfo.setGravity(Gravity.CENTER);
        focus.addView(dialInfo,matchWrap());
        largeTime=label("",46,C_TXT);largeTime.setGravity(Gravity.CENTER);
        largeTime.setTypeface(Typeface.DEFAULT_BOLD);largeTime.setPadding(0,dp(4),0,dp(9));
        focus.addView(largeTime,matchWrap());
        presets=row();
        for(final int[] pair:new int[][]{{15,3},{25,5},{50,10}}){
            Button b=button(pair[0]+" + "+pair[1],true);
            b.setOnClickListener(v->{workMin=pair[0];breakMin=pair[1];refreshDesk();});
            presets.addView(b,rowWeight());
        }
        focus.addView(presets,matchWrap());
        durationButton=button("自定义时长",true);
        durationButton.setOnClickListener(v->selectMinutes());
        focus.addView(durationButton,matchWrap());
        startButton=button("开始专注",false);
        startButton.setOnClickListener(v->send("DESK:START:"+workMin*60+":"+breakMin*60));
        focus.addView(startButton,matchWrap());
        timerControls=row();
        pauseButton=button("暂停",false);skipButton=button("提前休息",true);stopButton=button("结束",true);
        pauseButton.setOnClickListener(v->send(paused?"DESK:RESUME":"DESK:PAUSE"));
        skipButton.setOnClickListener(v->send("DESK:SKIP"));
        stopButton.setOnClickListener(v->send("DESK:STOP"));
        for(Button b:new Button[]{pauseButton,skipButton,stopButton})timerControls.addView(b,rowWeight());
        focus.addView(timerControls,matchWrap());
        timerStat=label("",13,C_SUB);timerStat.setGravity(Gravity.CENTER);
        timerStat.setPadding(0,dp(13),0,dp(14));focus.addView(timerStat,matchWrap());
        clockButton=button("空闲时显示时钟",true);
        clockButton.setOnClickListener(v->send("DESK:CLOCK:"+(clockOn?0:1)));
        focus.addView(clockButton,matchWrap());
        nightText=label("",14,C_TXT);nightText.setPadding(0,dp(20),0,dp(9));
        care.addView(nightText,matchWrap());
        LinearLayout hours=row();
        nightButton=button("设置时段",true);disableNight=button("关闭定时",true);
        nightButton.setOnClickListener(v->selectNight(-1));
        disableNight.setOnClickListener(v->send("DESK:NIGHT:OFF"));
        hours.addView(nightButton,rowWeight()); hours.addView(disableNight,rowWeight());
        care.addView(hours,matchWrap());
        movement=button("",true);
        movement.setOnClickListener(v->send("DESK:MOVE:"+(motionOn?0:1)));
        lifeButton=button("",true);lifeButton.setOnClickListener(v->send("LIFE:"+(lifeOn?0:1)));
        device.addView(lifeButton,matchWrap());device.addView(movement,matchWrap());
        refreshDesk();
    }

    private LinearLayout card() {
        LinearLayout c = new LinearLayout(this);
        c.setOrientation(LinearLayout.VERTICAL);
        c.setBackground(shape(C_CARD, C_LINE));
        c.setPadding(dp(16), dp(14), dp(16), dp(16));
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        p.topMargin=dp(14);
        p.bottomMargin = dp(12);
        c.setLayoutParams(p);
        return c;
    }

    private TextView section(String text) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(18);
        t.setTextColor(C_TXT);
        t.setTypeface(t.getTypeface(), Typeface.BOLD);
        t.setPadding(0, 0, 0, dp(10));
        return t;
    }

    private Button button(String text, boolean ghost) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextSize(13);
        b.setMinWidth(0); b.setMinimumWidth(0); b.setMinHeight(dp(46));
        b.setPadding(dp(5),dp(6),dp(5),dp(6));
        b.setStateListAnimator(null);
        b.setTypeface(b.getTypeface(), Typeface.BOLD);
        b.setTextColor(ghost ? C_TXT : C_BG);
        b.setBackground(shape(ghost ? C_CARD2 : C_TXT, ghost ? C_LINE : C_SELECTED));
        b.setAllCaps(false);
        return b;
    }

    private GradientDrawable shape(int fill, int stroke) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fill);
        d.setStroke(dp(1), stroke);
        d.setCornerRadius(dp(19));
        return d;
    }

    private LinearLayout.LayoutParams matchWrap() {
        return new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
    }
    private LinearLayout.LayoutParams wrap() {
        return new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
    }
    private LinearLayout.LayoutParams rowWeight() {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        p.setMargins(dp(3), 0, dp(3), 0);
        return p;
    }
    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density + 0.5f);
    }
    private void log(String s) {
        final String msg = s;
        ui.post(new Runnable() {
            public void run() { String value=msg + "\n" + tvLog.getText();tvLog.setText(value.substring(0,Math.min(value.length(),1200))); }
        });
    }

    // ============================================================
    //  蓝牙权限 / 扫描 / 连接
    // ============================================================
    private void initBt() {
        BluetoothManager bm = (BluetoothManager) getSystemService(Context.BLUETOOTH_SERVICE);
        btAdapter = bm == null ? null : bm.getAdapter();
        if (btAdapter == null) {
            toast("这台手机不支持蓝牙");
            btnConnect.setEnabled(false);
        }
    }

    private boolean hasBtPermissions() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            return checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN) == PackageManager.PERMISSION_GRANTED
                    && checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED;
        }
        return checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    private void requestBtPermissions() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            requestPermissions(new String[]{
                    Manifest.permission.BLUETOOTH_SCAN,
                    Manifest.permission.BLUETOOTH_CONNECT}, REQ_PERM);
        } else {
            requestPermissions(new String[]{Manifest.permission.ACCESS_FINE_LOCATION}, REQ_PERM);
        }
    }

    @Override
    public void onRequestPermissionsResult(int req, String[] perms, int[] grants) {
        super.onRequestPermissionsResult(req, perms, grants);
        if (req == REQ_PERM) {
            boolean ok = grants.length > 0;
            for (int r : grants) if (r != PackageManager.PERMISSION_GRANTED) ok = false;
            if (ok) startScanFlow();
            else toast("需要蓝牙/定位权限才能连接桌宠");
        }
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        if (req == REQ_ENABLE_BT && res == RESULT_OK) startScanFlow();
        if (req == REQ_ENABLE_BT && res == RESULT_CANCELED) {
            toast("需要打开蓝牙才能连接桌宠");
        }
    }

    private void startScanFlow() {
        if (btAdapter == null) { toast("不支持蓝牙"); return; }
        if (!hasBtPermissions()) { requestBtPermissions(); return; }
        if (!btAdapter.isEnabled()) {
            try {
                startActivityForResult(new Intent(BluetoothAdapter.ACTION_REQUEST_ENABLE), REQ_ENABLE_BT);
            } catch (Exception e) {
                toast("请到系统设置里打开蓝牙");
            }
            return;
        }
        startScan();
    }

    private void startScan() {
        if (!hasBtPermissions() || scanning) return;
        scanning = true;
        connAttempts = 0;
        btnConnect.setEnabled(false);
        btnConnect.setText("扫描中…");
        tvStatusText.setText("扫描中");
        tvStatusText.setTextColor(C_SUB);
        log("开始扫描 " + "DeskPet" + " …");
        try {
            scanner = btAdapter.getBluetoothLeScanner();
            if (scanner == null) throw new IllegalStateException("no scanner");
            List<ScanFilter> filters = new ArrayList<ScanFilter>();
            filters.add(new ScanFilter.Builder().setDeviceName("DeskPet").build());
            ScanSettings settings = new ScanSettings.Builder()
                    .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build();
            scanner.startScan(filters, settings, scanCb);
            ui.postDelayed(new Runnable() {
                public void run() {
                    if (scanning) {
                        stopScan();
                        log("没找到 DeskPet，请确认球已上电、且没被电脑占着");
                        resetConnUi();
                    }
                }
            }, 12000);
        } catch (Exception e) {
            scanning = false;
            log("扫描失败：" + e.getMessage());
            resetConnUi();
        }
    }

    private void stopScan() {
        if (scanner != null && scanning && hasBtPermissions()) {
            try { scanner.stopScan(scanCb); } catch (Exception ignored) {}
        }
        scanning = false;
    }

    private final ScanCallback scanCb = new ScanCallback() {
        @Override
        public void onScanResult(int callbackType, ScanResult result) {
            if (!scanning || !hasBtPermissions()) return;
            BluetoothDevice dev = result.getDevice();
            String name = dev.getName();
            if (name == null) name = "";
            if (name.contains("DeskPet")) {
                stopScan();
                log("找到 " + name + "，连接中…（连不上就按一下球上的 BOOT 键）");
                lastDev = dev;
                connAttempts = 0;
                // 停扫描后稍等一下再连，部分安卓 15 机型立刻连会失败
                ui.postDelayed(new Runnable() {
                    public void run() { connectGatt(lastDev); }
                }, 150);
            }
        }
        @Override
        public void onScanFailed(int err) {
            scanning = false;
            log("扫描失败 code=" + err);
            resetConnUi();
        }
    };

    private void connectGatt(BluetoothDevice dev) {
        if (dev == null) return;
        try {
            if (gatt != null) {
                try { gatt.disconnect(); gatt.close(); } catch (Exception ignored) {}
                gatt = null;
            }
            connAttempts++;
            servicesOk = false;
            // 显式指定 LE 传输，安卓 13+ 默认更稳
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                gatt = dev.connectGatt(this, false, gattCb, BluetoothDevice.TRANSPORT_LE);
            } else {
                gatt = dev.connectGatt(this, false, gattCb);
            }
            final BluetoothGatt attempt=gatt;
            ui.postDelayed(()->{if(attempt==gatt && !servicesOk && attempt!=null){log("连接超时");disconnect();}},15000);
        } catch (Exception e) {
            log("连接失败：" + e.getMessage());
            resetConnUi();
        }
    }

    private final BluetoothGattCallback gattCb = new BluetoothGattCallback() {
        @Override
        public void onConnectionStateChange(BluetoothGatt g, int status, int newState) {
            if (g!=gatt) return;
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                log("已连接(status=" + status + ")，发现服务…");
                try { g.requestConnectionPriority(BluetoothGatt.CONNECTION_PRIORITY_HIGH); } catch (Exception ignored) {}
                if (hasBtPermissions() && !g.requestMtu(185)) g.discoverServices();
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                ui.post(()->{if(gatt==null||gatt==g)clearWrites();});
                boolean wasReady = servicesOk;
                connected = false;
                servicesOk = false;
                rxChar = null;
                log("连接断开 status=" + status + " state=" + newState);
                try { g.close(); } catch (Exception ignored) {}
                if (gatt == g) gatt = null;
                if (!wasReady && connAttempts < 3 && lastDev != null && hasBtPermissions()) {
                    // 没连上就直接掉线（常见状态码 133/8）：自动重试，最多 3 次
                    log("连接没成功(status=" + status + ")，重试第 " + connAttempts + "/3 次…");
                    ui.post(new Runnable() {
                        public void run() {
                            tvStatusText.setText("重连中…");
                            tvStatusText.setTextColor(C_SUB);
                        }
                    });
                    ui.postDelayed(new Runnable() {
                        public void run() { connectGatt(lastDev); }
                    }, 800);
                    return;
                }
                ui.post(new Runnable() {
                    public void run() {
                        clearDesk();
                        tvStatusText.setText("未连接");
                        tvStatusText.setTextColor(C_SUB);
                        btnConnect.setText("扫描连接桌宠");
                        btnConnect.setEnabled(true);
                    }
                });
                if (!wasReady && connAttempts >= 3) {
                    log("连了 3 次都失败。请按一下球上的 BOOT 小按键（屏幕会亮起信号波），再点扫描连接。");
                }
            }
        }

        @Override
        public void onServicesDiscovered(BluetoothGatt g, int status) {
            if (g!=gatt) return;
            if (status != BluetoothGatt.GATT_SUCCESS) { log("服务发现失败 " + status); g.disconnect(); return; }
            BluetoothGattService svc = g.getService(NUS_SVC);
            if (svc == null) { log("未找到 NUS 服务"); g.disconnect(); return; }
            rxChar = svc.getCharacteristic(NUS_RX);
            BluetoothGattCharacteristic txChar = svc.getCharacteristic(NUS_TX);
            if (rxChar == null || txChar == null) { log("未找到 NUS 特征"); g.disconnect(); return; }
            BluetoothGattDescriptor d=txChar.getDescriptor(CCCD);
            if(d==null || !g.setCharacteristicNotification(txChar,true)){
                log("无法订阅状态");g.disconnect();return;
            }
            d.setValue(BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE);
            if(!g.writeDescriptor(d))g.disconnect();
        }

        @Override public void onMtuChanged(BluetoothGatt g,int mtu,int status){
            if(g==gatt && !servicesOk && !g.discoverServices())g.disconnect();
        }

        @Override public void onDescriptorWrite(BluetoothGatt g,BluetoothGattDescriptor d,int status) {
            if(g!=gatt || !CCCD.equals(d.getUuid()))return;
            if(status!=BluetoothGatt.GATT_SUCCESS){g.disconnect();return;}
            ui.post(()->{
                if(g!=gatt)return;
                connected=servicesOk=true;
                tvStatusText.setText("蓝牙已连接");
                tvStatusText.setTextColor(C_OK);
                btnConnect.setText("断开连接（让出蓝牙）");
                btnConnect.setEnabled(true);
                tvDev.setText("DeskPet　蓝牙已连接");
                log("已连接 DeskPet");
                send("PING");
                send("STATUS");
                syncTime();
            });
        }

        @Override public void onCharacteristicWrite(BluetoothGatt g,BluetoothGattCharacteristic c,int status){
            ui.post(()->{
                if(g!=gatt || c!=rxChar)return;
                ui.removeCallbacks(writeTimeout);
                writing=false;
                if(status!=BluetoothGatt.GATT_SUCCESS) {
                    log("指令未送达，状态码 "+status);
                    if(++failedWrites>=3){disconnect();return;}
                    if(!pending.contains("STATUS"))pending.addLast("STATUS");
                } else failedWrites=0;
                pumpWrites();
            });
        }

        @Override
        public void onCharacteristicChanged(BluetoothGatt g, BluetoothGattCharacteristic c) {
            if(g!=gatt)return;
            String resp = new String(c.getValue());
            final String r = resp;
            if(r.startsWith("OK:DESK:")){ui.post(()->{if(g==gatt)readDesk(r);});return;}
            if(r.startsWith("OK:LIFE:"))ui.post(()->{lifeOn=r.endsWith(":1");refreshDesk();});
            if(r.startsWith("ERR:")) log("设备返回 "+r);
            if(r.startsWith("OK:EYESONLY:"))ui.post(()->{eyesOnlyUi=r.endsWith(":1");refreshEyesButton();if(fishOn)send("STATUS");});
            if(r.startsWith("OK:GAZE:"))ui.post(()->{faceView.circle=r.endsWith(":CIRCLE");faceView.invalidate();if(fishOn)send("STATUS");});
            if (r.startsWith("OK:EXPR:") && r.length() > 8) {
                final String nm = r.substring(8);
                ui.post(new Runnable() {
                    public void run() { setCurExpr(nm); }
                });
            } else if (r.startsWith("OK:MODE:")) {
                final String sc = r.substring(8);
                ui.post(new Runnable() {
                    public void run() {
                        eyesOnlyUi=false; refreshEyesButton();
                        fishOn = "fish".equals(sc);
                        setCurExpr(fishOn ? "fish" : "happy");
                    }
                });
            } else if (r.startsWith("STATUS:")) {
                final String st = r;
                ui.post(new Runnable() {
                    public void run() { applyStatus(st); }
                });
            }
        }
    };

    private void disconnect() {
        remGen++; clearWrites();
        boolean was = connected;
        stopScan();
        lastDev = null;
        connAttempts = 0;
        servicesOk = false;
        if (gatt != null) {
            try { gatt.disconnect(); gatt.close(); } catch (Exception ignored) {}
            gatt = null;
        }
        connected = false;
        rxChar = null;
        resetConnUi();
        if (was && !isFinishing()) log("已断开连接，蓝牙已让出（电脑网页在手动重连后即可连上）");
    }

    private void clearDesk(){
        stopTrick();
        deskReady=false; phase=0; clockOn=false; quiet=false; hasMotion=false;
        paused=false; fromMinute=-1; toMinute=-1;
        refreshDesk();
        faceView.invalidate();
    }

    private void resetConnUi() {
        ui.post(new Runnable() {
            public void run() {
                clearDesk();
                tvStatusText.setText("未连接");
                tvStatusText.setTextColor(C_SUB);
                btnConnect.setText("扫描连接桌宠");
                btnConnect.setEnabled(true);
                tvDev.setText("设备：-");
            }
        });
    }

    // Android 在上一次 GATT 写回调前不能发下一条。拖动只保留最新位置。
    private final java.util.ArrayDeque<String> pending = new java.util.ArrayDeque<>();
    private boolean writing = false;
    private int writeRetries = 0, failedWrites = 0;
    private final Runnable writeTimeout = () -> {
        if(writing){log("蓝牙写入超时，请重新连接");disconnect();}
    };
    private void clearWrites() {
        ui.removeCallbacks(writeTimeout);
        pending.clear(); writing=false; writeRetries=0; failedWrites=0;
    }
    private void send(String cmd) {
        if(Looper.myLooper()!=Looper.getMainLooper()){ui.post(()->send(cmd));return;}
        if(trickIndex>=0&&(cmd.startsWith("EXPR:")||cmd.startsWith("EYESONLY:")||cmd.startsWith("MODE:")||
            cmd.startsWith("GAZE:")||cmd.startsWith("DESK:QUIET:")||cmd.equals("NEXT")))stopTrick();
        if(!connected || rxChar==null){
            if(!cmd.startsWith("GAZE:")) toast("请先在设备页连接桌宠");
            return;
        }
        if(cmd.startsWith("GAZE:")||cmd.startsWith("BRIGHT:")){
            String prefix=cmd.substring(0,cmd.indexOf(':')+1);
            java.util.Iterator<String> it=pending.iterator();
            while(it.hasNext())if(it.next().startsWith(prefix))it.remove();
        }
        if(pending.size()>=32){log("正在处理上一批操作");return;}
        pending.addLast(cmd);
        pumpWrites();
    }
    private void pumpWrites() {
        if(writing||pending.isEmpty()||!connected||gatt==null||rxChar==null)return;
        String cmd=pending.peekFirst();
        byte[] data=cmd.getBytes(java.nio.charset.StandardCharsets.US_ASCII);
        boolean sent;
        try {
            if(Build.VERSION.SDK_INT>=33)
                sent=gatt.writeCharacteristic(rxChar,data,BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT)==0;
            else{
                rxChar.setValue(data);
                sent=gatt.writeCharacteristic(rxChar);
            }
        }catch(Exception e){log("写入失败 "+e.getMessage());sent=false;}
        if(!sent){
            if(++writeRetries>3){log("蓝牙设备忙，请重新连接");disconnect();return;}
            ui.postDelayed(this::pumpWrites,60);
            return;
        }
        writing=true;writeRetries=0;
        pending.removeFirst();
        ui.postDelayed(writeTimeout,4000);
    }

    // ============================================================
    //  控制动作
    // ============================================================
    private void setExpr(int idx) {
        if (idx < 0 || idx >= EXPRS.length) return;
        if(!connected){switchPage(3);return;}
        remGen++;
        if(eyesOnlyUi)send("EYESONLY:0");
        send("EXPR:"+EXPRS[idx]);
    }

    private void setCurExpr(String nm) {
        for(int i=0;i<EXPRS.length;i++) if(EXPRS[i].equals(nm)){
            curExpr=nm; fishOn=i==10;
            tvCurExpr.setText(eyesOnlyUi?"纯眼睛":EXPR_CN[i]);
            faceView.circle=false;
            faceView.setMood(i);
            if(deskReady)updateTimerText();
            fishButton.setText(fishOn?"回到表情":"鱼缸");
            updateExprHighlight();
            break;
        }
    }

    private void updateExprHighlight() {
        for (int i = 0; i < exprButtons.size(); i++) {
            Button b = exprButtons.get(i);
            boolean on = EXPRS[i].equals(curExpr);
            b.setSelected(on); b.setTextColor(on ? C_ACCENT : C_TXT);
            b.setBackground(shape(on ? 0xcfffffff : 0, on ? C_SELECTED : 0));
        }
    }

    private void setGaze(int x, int y) {
        if(!connected)return;
        remGen++;
        gazeX = x; gazeY = y;
        faceView.setGaze(x, y);
        send("GAZE:" + x + ":" + y);
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_SHORT).show();
    }

    // ============================================================
    //  亮度同步 / 提醒 / 通知
    // ============================================================
    private void applyStatus(String r) {
        // STATUS:expr=happy,bright=80,eyes=0,scene=face
        try {
            String body = r.substring(7);
            String expr = null, scene = null;
            int bright = -1, eyes = -1;
            for (String kv : body.split(",")) {
                int eq = kv.indexOf('=');
                if (eq <= 0) continue;
                String k = kv.substring(0, eq).trim(), v = kv.substring(eq + 1).trim();
                if ("expr".equals(k)) expr = v;
                else if ("life".equals(k)) lifeOn="1".equals(v);
                else if ("scene".equals(k)) scene = v;
                else if ("bright".equals(k)) bright = Integer.parseInt(v);
                else if ("eyes".equals(k)) eyes = Integer.parseInt(v);
            }
            if (bright >= 0) {
                brightVal = Math.max(5, Math.min(100, bright));
                brightSeek.setProgress(brightVal);
                tvBrightVal.setText(brightVal + "%");
            }
            if (scene != null) {
                fishOn = "fish".equals(scene);
                if (fishOn) expr = "fish";
            }
            if (eyes >= 0) {
                eyesOnlyUi = eyes == 1;
                Button eb = null; // 纯眼睛按钮文本在下面统一刷新
                refreshEyesButton();
            }
            if (expr != null) setCurExpr(expr);
        } catch (Exception ignored) {}
    }

    private Button btnEyesRef;
    private void refreshEyesButton() {
        Button b = btnEyesRef;
        if (b == null) return;
        b.setTag(Boolean.valueOf(eyesOnlyUi));
        b.setText(eyesOnlyUi ? "恢复完整表情" : "纯眼睛模式");
        setCurExpr(curExpr);
        faceView.setEyesOnly(eyesOnlyUi);
    }

    private void refreshReminderUi(Reminder rm) {
        if (rm.tvCount == null) return;
        rm.btnToggle.setText(rm.enabled ? "已开启" : "开启");
        rm.btnToggle.setBackground(shape(rm.enabled ? 0xffede9ff : C_CARD2, rm.enabled ? C_SELECTED : C_LINE));
        rm.btnToggle.setTextColor(rm.enabled ? C_ACCENT : C_TXT);
        rm.btnInterval.setText("每 " + rm.interval + " 分");
        if (!rm.enabled) {
            rm.tvCount.setText("未开启");
            rm.tvCount.setTextColor(C_SUB);
        }
    }

    private long nextNotificationAt;

    private String blockedReminder() {
        if (deskReady && quiet) return "安静模式中";
        if (deskReady && phase == 1) return "专注中";
        if (android.os.SystemClock.elapsedRealtime() < nextNotificationAt) return "上一条提醒展示中";
        return null;
    }

    private void tickReminders() {
        long now = System.currentTimeMillis();
        Reminder first = null;
        for (Reminder rm : reminders) {
            if (rm.enabled && rm.tvCount != null && now >= rm.nextAt &&
                (first == null || rm.nextAt < first.nextAt)) first = rm;
        }
        if (first != null && blockedReminder() == null) {
            first.nextAt = now + first.interval * 60000L;
            triggerReminder(first);
        }
        for (Reminder rm : reminders) {
            if (rm.tvCount == null || !rm.enabled) continue;
            long remain = Math.max(0, (rm.nextAt - now + 999) / 1000L);
            String next = remain == 0 ? "等待提醒 · " + blockedReminder()
                : String.format("下次 %d:%02d 后", remain / 60, remain % 60);
            rm.tvCount.setText(next);
            rm.tvCount.setTextColor(C_ACCENT);
        }
    }

    private void triggerReminder(Reminder rm) {
        String hold = blockedReminder();
        if (hold != null) { toast(hold); return; }
        nextNotificationAt = android.os.SystemClock.elapsedRealtime() + 18000;
        toast(rm.name + " · " + rm.desc);
        vibrate();
        showNotification(rm.name, rm.desc);
        log("提醒 " + rm.name);
        if (!connected || (deskReady && (clockOn || phase != 0))) return;
        final String prevExpr = curExpr;
        final boolean wasEyes = eyesOnlyUi;
        final boolean wasFish = fishOn;
        final int gen = ++remGen;
        send("EYESONLY:0");
        send("EXPR:" + ("sit".equals(rm.kind) ? "stretch" : "drink"));
        ui.postDelayed(new Runnable() {
            public void run() {
                if (gen != remGen || !connected) return;
                if (wasFish) send("MODE:fish");
                else {
                    send("EXPR:" + (prevExpr == null || prevExpr.equals("fish") ? "happy" : prevExpr));
                    if (wasEyes) send("EYESONLY:1");
                }
            }
        }, 15000);
    }

    private void vibrate() {
        try {
            Vibrator v = (Vibrator) getSystemService(Context.VIBRATOR_SERVICE);
            if (v == null) return;
            if (Build.VERSION.SDK_INT >= 26) {
                v.vibrate(VibrationEffect.createOneShot(350, VibrationEffect.DEFAULT_AMPLITUDE));
            } else {
                v.vibrate(350);
            }
        } catch (Exception ignored) {}
    }

    private void initNotifyChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            try {
                NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
                NotificationChannel ch = new NotificationChannel(NOTIFY_CHANNEL, "笃小球提醒",
                        NotificationManager.IMPORTANCE_HIGH);
                ch.enableVibration(true);
                if (nm != null) nm.createNotificationChannel(ch);
            } catch (Exception ignored) {}
        }
    }

    private void showNotification(String title, String text) {
        try {
            NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            if (nm == null) return;
            Intent it = new Intent(this, MainActivity.class);
            it.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP);
            int flags = PendingIntent.FLAG_UPDATE_CURRENT;
            if (Build.VERSION.SDK_INT >= 23) flags |= PendingIntent.FLAG_IMMUTABLE;
            PendingIntent pi = PendingIntent.getActivity(this, 0, it, flags);
            Notification.Builder b = (Build.VERSION.SDK_INT >= 26)
                    ? new Notification.Builder(this, NOTIFY_CHANNEL)
                    : new Notification.Builder(this);
            b.setSmallIcon(android.R.drawable.ic_popup_reminder)
                    .setContentTitle("笃小球 · " + title)
                    .setContentText(text)
                    .setContentIntent(pi)
                    .setAutoCancel(true);
            nm.notify((int) (System.currentTimeMillis() % 100000), b.build());
        } catch (Exception ignored) {}
    }

    // ============================================================
    private Bitmap roundIcon(Bitmap source,int size) {
        Bitmap bmp=Bitmap.createBitmap(size,size,Bitmap.Config.ARGB_8888);
        Canvas c=new Canvas(bmp);
        Paint paint=new Paint(Paint.ANTI_ALIAS_FLAG|Paint.FILTER_BITMAP_FLAG);
        android.graphics.BitmapShader shader=new android.graphics.BitmapShader(source,Shader.TileMode.CLAMP,Shader.TileMode.CLAMP);
        android.graphics.Matrix m=new android.graphics.Matrix();
        m.setScale(size/(float)source.getWidth(),size/(float)source.getHeight());
        shader.setLocalMatrix(m);
        paint.setShader(shader);
        c.drawCircle(size/2f,size/2f,size/2f,paint);
        return bmp;
    }

    // 预览与圆屏使用同一批美术资源。画布以 480 为基准，缩放交给硬件。
    private class FaceView extends View {
        private final Paint paint=new Paint(Paint.ANTI_ALIAS_FLAG|Paint.FILTER_BITMAP_FLAG);
        private final android.graphics.Path clip=new android.graphics.Path();
        private final Paint dialPaint=new Paint(Paint.ANTI_ALIAS_FLAG|Paint.FILTER_BITMAP_FLAG);
        private final android.graphics.Rect digitRect=new android.graphics.Rect();
        private final RectF digitBox=new RectF(),dialRect=new RectF(24,24,456,456);
        private void digit(Canvas c,int number,int x){
            digitRect.set(number*64,0,number*64+64,96);
            digitBox.set(x,200,x+64,296);
            c.drawBitmap(asset("dial"),digitRect,digitBox,dialPaint);
        }
        private void drawDeskDial(Canvas c){
            boolean clock=phase==0,rest=phase==2;
            int seconds=clock?localDay():timeLeft();
            int a=clock?seconds/3600:seconds/60,b=clock?seconds/60%60:seconds%60;
            int accent=paused?0xffffdf9c:rest?0xff74dfcf:0xffb5a6ff;
            float pct=clock?(seconds%60)/60f:seconds/(float)Math.max(1,totalSecs);
            Paint pen=dialPaint;
            pen.setStyle(Paint.Style.STROKE);pen.setStrokeWidth(9);
            pen.setStrokeCap(Paint.Cap.ROUND);
            pen.setColor(0xff20243b);c.drawCircle(240,240,216,pen);
            pen.setColor(accent);c.drawArc(dialRect,-90,360*pct,false,pen);
            pen.setStyle(Paint.Style.FILL);
            c.drawCircle(240+216*(float)Math.sin(pct*Math.PI*2),240-216*(float)Math.cos(pct*Math.PI*2),9,pen);
            for(int j=0;j<12;j++){
                float dx=(float)Math.sin(j*Math.PI/6),dy=(float)Math.cos(j*Math.PI/6);
                pen.setColor(0xff7b7a92);c.drawCircle(240+196*dx,240+196*dy,3,pen);
                if(clock){pen.setColor(accent);c.drawCircle(240+24*dx,352+24*dy,3,pen);}
            }
            for(int sign=-1;sign<=1;sign+=2){
                int cx=240+sign*48;
                pen.setColor(Color.WHITE);pen.setStrokeWidth(15);
                if(rest||paused){
                    pen.setStrokeWidth(9);
                    c.drawLine(cx-11,124,cx,128,pen);c.drawLine(cx,128,cx+11,124,pen);
                } else c.drawLine(cx,108,cx,129,pen);
                pen.setColor(0xffff73ac);pen.setStrokeWidth(7);
                c.drawLine(235+sign*71,146,245+sign*71,146,pen);
            }
            pen.setStyle(Paint.Style.STROKE);pen.setColor(Color.WHITE);
            c.drawArc(219,121,261,156,24,132,false,pen);
            pen.setStyle(Paint.Style.FILL);
            digit(c,a/10,83);digit(c,a%10,152);digit(c,b/10,264);digit(c,b%10,333);
            pen.setColor(accent);c.drawCircle(240,232,7,pen);c.drawCircle(240,264,7,pen);
            pen.setStrokeWidth(paused?11:5);
            if(paused){
                c.drawLine(230,338,230,366,pen);c.drawLine(250,338,250,366,pen);
            } else if(clock){
                c.drawLine(240,339,240,352,pen);c.drawLine(240,352,250,358,pen);
            } else if(rest){
                pen.setStyle(Paint.Style.STROKE);
                c.drawRoundRect(217,345,255,369,6,6,pen);
                c.drawArc(249,349,266,362,-85,170,false,pen);
                c.drawLine(228,328,226,336,pen);c.drawLine(242,328,240,336,pen);
            } else {
                for(int sign=-1;sign<=1;sign+=2){
                    int edge=240+26*sign;
                    c.drawLine(240,340,edge,334,pen);c.drawLine(edge,334,edge,363,pen);
                    c.drawLine(240,369,edge,363,pen);
                }
                c.drawLine(240,340,240,369,pen);
            }
        }
        private final Shader rim=new android.graphics.LinearGradient(0,0,400,480,
                new int[]{0xffffffff,0xff858598,0xfff7f7ff,0xffa5a4b8},null,Shader.TileMode.CLAMP);
        private final Shader shine=new android.graphics.RadialGradient(150,-140,324,
                0xaaffffff,0x00ffffff,Shader.TileMode.CLAMP);
        private final RectF base=new RectF(83,491,397,520);
        private float x=0,y=0;
        private int mood=6;
        private boolean circle;
        private final int[][] fish = {{158,140,30},{330,208,-26},{210,263,38},{365,312,-24},
                {126,335,32},{45,195,49},{85,211,46},{102,184,44},{320,285,-47}};
        private final long started=android.os.SystemClock.uptimeMillis();
        FaceView(Context context){
            super(context);
            clip.addCircle(240,240,239,android.graphics.Path.Direction.CW);
            setContentDescription("桌宠表情预览");
        }
        void setGaze(int a,int b){circle=false;invalidate();}
        void setEyesOnly(boolean on){invalidate();}
        void setMood(int index){mood=index;invalidate();}
        void layer(Canvas cv,String key,float px,float py,boolean mirror) {
            Bitmap b=asset(key);
            cv.save();
            cv.translate(px,py);
            if(mirror)cv.scale(-1,1);
            cv.drawBitmap(b,-b.getWidth()/2f,-b.getHeight()/2f,paint);
            cv.restore();
        }
        @Override protected void onDraw(Canvas cv) {
            super.onDraw(cv);
            float scale=getWidth()/548f;
            cv.save();cv.scale(scale,scale);cv.translate(34,20);
            paint.setColor(0x38ffffff);
            cv.drawOval(base,paint);
            paint.setShader(rim);
            cv.drawCircle(240,240,256,paint);
            paint.setShader(null);
            cv.clipPath(clip);
            cv.drawColor(0xff080c18);
            float time=(android.os.SystemClock.uptimeMillis()-started)*.001f;
            float tx=circle?(float)Math.sin(time/1.4f)*70:gazeX;
            float ty=circle?(float)Math.cos(time/1.75f)*45:gazeY;
            x+=(tx-x)*.26f;y+=(ty-y)*.26f;
            if(deskReady && quiet){cv.restore();return;}
            if(trickIndex>=0){
                int id=trickPose==-2?0:trickPose==-1?6:trickPose;
                long ms=android.os.SystemClock.uptimeMillis()-poseAt;
                float t=ms*.001f;
                float dx=trickPose==-1?(float)Math.sin(t*2.35)*26:(float)Math.sin(t*2.1)*8;
                float dy=trickPose==-1?-22:trickPose==-2?-10:(float)Math.sin(t*5.2)*4;
                float tilt=id==1?-5:id==4?4:trickPose==-2?6:0;
                layer(cv,"eye"+id,136+dx,172+dy-tilt,false);
                layer(cv,"eye"+id,344+dx,172+dy+tilt,true);
                if(trickPose==-1)layer(cv,"thought"+(ms/290%3),240,313,false);
                else layer(cv,"mouth"+id,240+dx/2,322+dy/2,false);
                if(id!=1&&id!=5&&id!=6){
                    layer(cv,"cheek",76,278,false);
                    layer(cv,"cheek",404,278,false);
                }
                postInvalidateDelayed(33);
            } else if(deskReady && (phase!=0||clockOn)) drawDeskDial(cv);
            else if(mood==10){
                layer(cv,"reef",240,240,false);
                for(int i=0;i<fish.length;i++){
                    float phase=time*(i<5?6.4f:10f)+i;
                    int speed=fish[i][2];
                    float pos=((fish[i][0]+68+time*speed)%1232+1232)%1232;
                    float cy=fish[i][1]+(float)Math.sin(phase*.27f)*(i<5?13:6);
                    int tail=1+Math.round((float)Math.sin(phase));
                    layer(cv,"fin"+Math.min(i,5)+"_"+tail,548-Math.abs(616-pos),cy,(speed<0)!=(pos>616));
                }
                postInvalidateDelayed(33);
            }else{
                float dx=x*(eyesOnlyUi?.85f:.58f),dy=y*(eyesOnlyUi?1.46f:.4f);
                float ey=(eyesOnlyUi?236:172)+dy;
                float limit=(float)Math.sqrt(173*173-(ey-240)*(ey-240));
                float span=Math.min(eyesOnlyUi?92:104,Math.max(69,limit-Math.abs(dx)));
                dx=Math.copySign(Math.min(Math.abs(dx),Math.max(0,limit-span)),dx);
                layer(cv,"eye"+mood,240-span+dx,ey,false);
                layer(cv,"eye"+mood,240+span+dx,ey,true);
                if(!eyesOnlyUi) {
                    layer(cv,"mouth"+mood,240+dx/2,322+dy/2,false);
                    if(mood!=1 && mood!=5 && mood!=6) {
                        layer(cv,"cheek",76,278,false);
                        layer(cv,"cheek",404,278,false);
                    }
                }
            }
            cv.drawColor(Color.argb((100-brightVal)*2,8,12,24));
            paint.setShader(shine);
            cv.drawCircle(240,240,240,paint);
            paint.setShader(null);
            cv.restore();
            if(!(deskReady&&(phase!=0||clockOn))&&(circle||Math.abs(x-tx)>.5f||Math.abs(y-ty)>.5f))postInvalidateOnAnimation();
        }
    }

    //  视线摇杆
    // ============================================================
    private class PadView extends View {
        private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        private float kx = -1, ky = -1;

        PadView(Context c) { super(c); }

        @Override
        protected void onDraw(Canvas cv) {
            super.onDraw(cv);
            int w = getWidth(), h = getHeight();
            if (w <= 0 || h <= 0) return;
            float cx = w / 2f, cy = h / 2f, r = Math.min(w, h) / 2f - dp(6);
            p.setStyle(Paint.Style.FILL);
            p.setColor(0x125345a5);
            cv.drawCircle(cx, cy, r, p);
            p.setColor(C_LINE);
            p.setStrokeWidth(dp(1));
            p.setStyle(Paint.Style.STROKE);
            cv.drawCircle(cx, cy, r, p);
            cv.drawLine(cx, cy - r * 0.9f, cx, cy + r * 0.9f, p);
            cv.drawLine(cx - r * 0.9f, cy, cx + r * 0.9f, cy, p);
            p.setStyle(Paint.Style.FILL);
            if (kx < 0) { kx = cx; ky = cy; }
            p.setColor(C_ACCENT);
            p.setShadowLayer(dp(8), 0, 0, C_ACCENT);
            cv.drawCircle(kx, ky, dp(10), p);
            p.setShadowLayer(0, 0, 0, 0);
        }

        @Override
        public boolean onTouchEvent(MotionEvent e) {
            int w = getWidth(), h = getHeight();
            float cx = w / 2f, cy = h / 2f, r = Math.min(w, h) / 2f - dp(10);
            float x = e.getX(), y = e.getY();
            float nx = (x - cx) / r, ny = (y - cy) / r;
            float d = (float) Math.sqrt(nx * nx + ny * ny);
            if (d > 1f) { nx /= d; ny /= d; }
            kx = cx + nx * r; ky = cy + ny * r;
            int gx = Math.round(nx * 100), gy = Math.round(ny * 100);
            boolean done=e.getAction()==MotionEvent.ACTION_UP || e.getAction()==MotionEvent.ACTION_CANCEL;
            getParent().requestDisallowInterceptTouchEvent(!done);
            if (done) {
                gx = 0; gy = 0; kx = cx; ky = cy;
            }
            invalidate();
            setGaze(gx, gy);
            return true;
        }
    }
}
