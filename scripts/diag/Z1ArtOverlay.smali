.class public final LZ1ArtOverlay;
.super Ljava/lang/Object;

# Pie system process. Keep the existing bootanim layer alive underneath.
.method public static main([Ljava/lang/String;)V
    .locals 13
    new-instance v0, Ljava/util/zip/ZipFile;
    const-string v1, "/system/media/bootanimation-optimizing.zip"
    invoke-direct {v0,v1}, Ljava/util/zip/ZipFile;-><init>(Ljava/lang/String;)V
    new-instance v1, Landroid/view/SurfaceSession;
    invoke-direct {v1}, Landroid/view/SurfaceSession;-><init>()V
    new-instance v2, Landroid/view/SurfaceControl$Builder;
    invoke-direct {v2,v1}, Landroid/view/SurfaceControl$Builder;-><init>(Landroid/view/SurfaceSession;)V
    const-string v3, "Z1ArtOverlay"
    invoke-virtual {v2,v3}, Landroid/view/SurfaceControl$Builder;->setName(Ljava/lang/String;)Landroid/view/SurfaceControl$Builder;
    const/16 v4, 240
    const/16 v5, 320
    invoke-virtual {v2,v4,v5}, Landroid/view/SurfaceControl$Builder;->setSize(II)Landroid/view/SurfaceControl$Builder;
    invoke-virtual {v2}, Landroid/view/SurfaceControl$Builder;->build()Landroid/view/SurfaceControl;
    move-result-object v2
    new-instance v4, Landroid/view/Surface;
    invoke-direct {v4}, Landroid/view/Surface;-><init>()V
    invoke-virtual {v4,v2}, Landroid/view/Surface;->copyFrom(Landroid/view/SurfaceControl;)V
    const/4 v5, 0
    const/4 v6, 0
    :frame
    const-string v7, "service.bootanim.exit"
    const/4 v8, 0
    invoke-static {v7,v8}, Landroid/os/SystemProperties;->getBoolean(Ljava/lang/String;Z)Z
    move-result v7
    if-nez v7, :done
    new-instance v7, Ljava/lang/StringBuilder;
    invoke-direct {v7}, Ljava/lang/StringBuilder;-><init>()V
    const-string v8, "part1/0000"
    invoke-virtual {v7,v8}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;
    invoke-virtual {v7,v5}, Ljava/lang/StringBuilder;->append(I)Ljava/lang/StringBuilder;
    const-string v8, ".png"
    invoke-virtual {v7,v8}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;
    invoke-virtual {v7}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;
    move-result-object v7
    invoke-virtual {v0,v7}, Ljava/util/zip/ZipFile;->getEntry(Ljava/lang/String;)Ljava/util/zip/ZipEntry;
    move-result-object v7
    if-eqz v7, :done
    invoke-virtual {v0,v7}, Ljava/util/zip/ZipFile;->getInputStream(Ljava/util/zip/ZipEntry;)Ljava/io/InputStream;
    move-result-object v7
    invoke-static {v7}, Landroid/graphics/BitmapFactory;->decodeStream(Ljava/io/InputStream;)Landroid/graphics/Bitmap;
    move-result-object v8
    invoke-virtual {v7}, Ljava/io/InputStream;->close()V
    if-eqz v8, :done
    const/4 v9, 0
    invoke-virtual {v4,v9}, Landroid/view/Surface;->lockCanvas(Landroid/graphics/Rect;)Landroid/graphics/Canvas;
    move-result-object v7
    const/4 v10, 0
    invoke-virtual {v7,v8,v10,v10,v9}, Landroid/graphics/Canvas;->drawBitmap(Landroid/graphics/Bitmap;FFLandroid/graphics/Paint;)V
    invoke-virtual {v4,v7}, Landroid/view/Surface;->unlockCanvasAndPost(Landroid/graphics/Canvas;)V
    invoke-virtual {v8}, Landroid/graphics/Bitmap;->recycle()V
    if-nez v6, :delay
    new-instance v7, Landroid/view/SurfaceControl$Transaction;
    invoke-direct {v7}, Landroid/view/SurfaceControl$Transaction;-><init>()V
    const v8, 0x70000000
    invoke-virtual {v7,v2,v8}, Landroid/view/SurfaceControl$Transaction;->setLayer(Landroid/view/SurfaceControl;I)Landroid/view/SurfaceControl$Transaction;
    invoke-virtual {v7,v2}, Landroid/view/SurfaceControl$Transaction;->show(Landroid/view/SurfaceControl;)Landroid/view/SurfaceControl$Transaction;
    invoke-virtual {v7}, Landroid/view/SurfaceControl$Transaction;->apply()V
    const-string v8, "frame posted and layer submitted"
    invoke-static {v3,v8}, Landroid/util/Log;->i(Ljava/lang/String;Ljava/lang/String;)I
    const/4 v6, 1
    :delay
    const-wide/16 v10, 250
    invoke-static {v10,v11}, Landroid/os/SystemClock;->sleep(J)V
    add-int/lit8 v5, v5, 1
    rem-int/lit8 v5, v5, 10
    goto/16 :frame
    :done
    invoke-virtual {v4}, Landroid/view/Surface;->release()V
    invoke-virtual {v2}, Landroid/view/SurfaceControl;->destroy()V
    invoke-virtual {v0}, Ljava/util/zip/ZipFile;->close()V
    return-void
.end method
