.class public final Lcom/android/settings/notification/Z1SpeakerVolumePreference;
.super Landroid/support/v14/preference/SwitchPreference;


# direct methods
.method public constructor <init>(Landroid/content/Context;)V
    .registers 4

    invoke-direct {p0, p1}, Landroid/support/v14/preference/SwitchPreference;-><init>(Landroid/content/Context;)V

    const/4 v0, 0x0

    invoke-virtual {p0, v0}, Landroid/support/v7/preference/Preference;->setPersistent(Z)V

    const/4 v0, 0x2

    invoke-virtual {p0, v0}, Landroid/support/v7/preference/Preference;->setOrder(I)V

    const-string v0, "\u9ad8\u97f3\u91cf\u6a21\u5f0f"

    invoke-virtual {p0, v0}, Landroid/support/v7/preference/Preference;->setTitle(Ljava/lang/CharSequence;)V

    const/4 v0, 0x0

    const-string v1, "persist.sys.z1.spk_high"

    invoke-static {v1, v0}, Landroid/os/SystemProperties;->getBoolean(Ljava/lang/String;Z)Z

    move-result v0

    invoke-direct {p0, v0}, Lcom/android/settings/notification/Z1SpeakerVolumePreference;->updateSummary(Z)V

    return-void
.end method

.method private updateSummary(Z)V
    .registers 3

    if-eqz p1, :cond_z1_norm_sum

    const-string v0, "\u9ad8\u97f3\u91cf\u589e\u5f3a\u5df2\u5f00\u542f\uff08\u5916\u653e\u54cd\u5ea6\u9ad8\u4e8e\u539f\u5382\uff0c\u8bf7\u6ce8\u610f\u4fdd\u62a4\u542c\u529b\uff09"

    goto :goto_z1_set_sum

    :cond_z1_norm_sum
    const-string v0, "\u6807\u51c6\u539f\u5382\u5916\u653e\u97f3\u91cf\uff08\u5df2\u5bf9\u9f50\u539f\u5382\u54cd\u5ea6\uff09\uff1b\u5f00\u542f\u53ef\u8fdb\u4e00\u6b65\u589e\u5f3a\u97f3\u91cf"

    :goto_z1_set_sum
    invoke-virtual {p0, v0}, Landroid/support/v7/preference/Preference;->setSummary(Ljava/lang/CharSequence;)V

    return-void
.end method


# virtual methods
.method public setChecked(Z)V
    .registers 2

    invoke-super {p0, p1}, Landroid/support/v14/preference/SwitchPreference;->setChecked(Z)V

    invoke-direct {p0, p1}, Lcom/android/settings/notification/Z1SpeakerVolumePreference;->updateSummary(Z)V

    return-void
.end method

.method public callChangeListener(Ljava/lang/Object;)Z
    .registers 8

    check-cast p1, Ljava/lang/Boolean;

    invoke-virtual {p1}, Ljava/lang/Boolean;->booleanValue()Z

    move-result v0

    const-string v1, "persist.sys.z1.spk_high"

    if-eqz v0, :cond_f

    const-string v2, "1"

    const-string v3, "z1_speaker_high_volume=1"

    goto :goto_13

    :cond_f
    const-string v2, "0"

    const-string v3, "z1_speaker_high_volume=0"

    :goto_13
    :try_start_13
    invoke-virtual {p0}, Landroid/support/v7/preference/Preference;->getContext()Landroid/content/Context;

    move-result-object v4

    const-string v5, "audio"

    invoke-virtual {v4, v5}, Landroid/content/Context;->getSystemService(Ljava/lang/String;)Ljava/lang/Object;

    move-result-object v4

    check-cast v4, Landroid/media/AudioManager;

    if-eqz v4, :cond_4c

    invoke-static {v1}, Landroid/os/SystemProperties;->get(Ljava/lang/String;)Ljava/lang/String;

    move-result-object v5

    invoke-static {v1, v2}, Landroid/os/SystemProperties;->set(Ljava/lang/String;Ljava/lang/String;)V
    :try_end_28
    .catch Ljava/lang/RuntimeException; {:try_start_13 .. :try_end_28} :catch_4b

    :try_start_28
    invoke-static {v1}, Landroid/os/SystemProperties;->get(Ljava/lang/String;)Ljava/lang/String;

    move-result-object v0

    invoke-virtual {v2, v0}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v0

    if-eqz v0, :cond_38

    invoke-virtual {v4, v3}, Landroid/media/AudioManager;->setParameters(Ljava/lang/String;)V
    :try_end_35
    .catch Ljava/lang/RuntimeException; {:try_start_28 .. :try_end_35} :catch_37

    move-object v0, p1

    check-cast v0, Ljava/lang/Boolean;

    invoke-virtual {v0}, Ljava/lang/Boolean;->booleanValue()Z

    move-result v0

    invoke-direct {p0, v0}, Lcom/android/settings/notification/Z1SpeakerVolumePreference;->updateSummary(Z)V

    const/4 v0, 0x1

    return v0

    :catch_37
    move-exception v0

    :cond_38
    :try_start_38
    invoke-static {v1, v5}, Landroid/os/SystemProperties;->set(Ljava/lang/String;Ljava/lang/String;)V

    const/4 v0, 0x0

    invoke-static {v1, v0}, Landroid/os/SystemProperties;->getBoolean(Ljava/lang/String;Z)Z

    move-result v0

    invoke-direct {p0, v0}, Lcom/android/settings/notification/Z1SpeakerVolumePreference;->updateSummary(Z)V

    if-eqz v0, :cond_45

    const-string v3, "z1_speaker_high_volume=1"

    goto :goto_47

    :cond_45
    const-string v3, "z1_speaker_high_volume=0"

    :goto_47
    invoke-virtual {v4, v3}, Landroid/media/AudioManager;->setParameters(Ljava/lang/String;)V
    :try_end_4a
    .catch Ljava/lang/RuntimeException; {:try_start_38 .. :try_end_4a} :catch_4b

    goto :goto_4c

    :catch_4b
    move-exception v0

    :cond_4c
    :goto_4c
    const/4 v0, 0x0

    return v0
.end method
