.class public final LProbe;
.super Ljava/lang/Object;

.method public static main([Ljava/lang/String;)V
    .locals 7
    const/4 v4, 0
    const/4 v5, 1
    aget-object v0, p0, v4
    const-string v1, "arm"
    const-string v2, "speed"
    aget-object v3, p0, v5
    const/4 v5, 0
    invoke-static/range {v0 .. v5}, Ldalvik/system/DexFile;->getDexOptNeeded(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;ZZ)I
    move-result v0
    sget-object v1, Ljava/lang/System;->out:Ljava/io/PrintStream;
    invoke-virtual {v1,v0}, Ljava/io/PrintStream;->println(I)V
    return-void
.end method
