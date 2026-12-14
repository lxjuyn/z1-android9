.class public final LZ1Starting;
.super Ljava/lang/Object;

# One short-lived Android window. init stops the process at boot completion.
.method public static main([Ljava/lang/String;)V
    .locals 4
    invoke-static {}, Landroid/os/Looper;->prepareMainLooper()V
    invoke-static {}, Landroid/app/ActivityThread;->systemMain()Landroid/app/ActivityThread;
    move-result-object v0
    invoke-virtual {v0}, Landroid/app/ActivityThread;->getSystemContext()Landroid/app/ContextImpl;
    move-result-object v0
    new-instance v1, Landroid/app/ProgressDialog;
    invoke-direct {v1,v0}, Landroid/app/ProgressDialog;-><init>(Landroid/content/Context;)V
    const-string v2, "安卓正在启动…"
    invoke-virtual {v1,v2}, Landroid/app/ProgressDialog;->setMessage(Ljava/lang/CharSequence;)V
    const/4 v2, 0x1
    invoke-virtual {v1,v2}, Landroid/app/ProgressDialog;->setIndeterminate(Z)V
    invoke-virtual {v1}, Landroid/app/Dialog;->getWindow()Landroid/view/Window;
    move-result-object v0
    # TYPE_BOOT_PROGRESS, non-focusable, no touches intercepted.
    const/16 v2, 2021
    invoke-virtual {v0,v2}, Landroid/view/Window;->setType(I)V
    const/16 v2, 0x18
    invoke-virtual {v0,v2}, Landroid/view/Window;->addFlags(I)V
    const-string v2, "sys.boot_completed"
    const/4 v3, 0
    invoke-static {v2,v3}, Landroid/os/SystemProperties;->getBoolean(Ljava/lang/String;Z)Z
    move-result v2
    if-nez v2, :done
    invoke-virtual {v1}, Landroid/app/Dialog;->show()V
    invoke-static {}, Landroid/os/Looper;->loop()V
    :done
    return-void
.end method
