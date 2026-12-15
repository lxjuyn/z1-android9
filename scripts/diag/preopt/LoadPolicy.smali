.class public final LLoadPolicy;
.super Ljava/lang/Object;

.method public static main([Ljava/lang/String;)V
    .locals 3
    const-string v0, "com.android.server.net.NetworkPolicyManagerService"
    const/4 v1, 0
    invoke-static {}, Ljava/lang/ClassLoader;->getSystemClassLoader()Ljava/lang/ClassLoader;
    move-result-object v2
    invoke-static {v0,v1,v2}, Ljava/lang/Class;->forName(Ljava/lang/String;ZLjava/lang/ClassLoader;)Ljava/lang/Class;
    move-result-object v0
    sget-object v1, Ljava/lang/System;->out:Ljava/io/PrintStream;
    invoke-virtual {v1,v0}, Ljava/io/PrintStream;->println(Ljava/lang/Object;)V
    return-void
.end method
