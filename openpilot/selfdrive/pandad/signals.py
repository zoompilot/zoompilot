import signal


# Reserved for a conservative, managed reset/recover request. The wrapper owns
# the Panda lifecycle; callers must never open the Panda directly.
PANDA_RECOVERY_SIGNAL = signal.SIGUSR1
