using System;
using System.Runtime.InteropServices;

namespace CodexAccountSwitcher
{
    internal sealed class WakeActivity
    {
        private const ulong BreakMilliseconds = 4UL * 60 * 60 * 1000;
        private readonly Func<ulong> tick;
        private readonly Func<uint?> lastInput;
        private ulong? awaySince;
        private ulong? previousInput;
        private ulong? suspendedSince;
        private ulong? resumeInput;
        private bool suspended;

        internal WakeActivity() : this(GetTickCount64, ReadLastInput) { }

        internal WakeActivity(Func<ulong> tick, Func<uint?> lastInput)
        {
            this.tick = tick;
            this.lastInput = lastInput;
            previousInput = tick();
        }

        internal void MarkAway()
        {
            ulong now = tick();
            if (!awaySince.HasValue || now < awaySince.Value) awaySince = now;
        }

        internal void MarkSuspended()
        {
            ulong now = tick();
            if (!suspendedSince.HasValue || now < suspendedSince.Value) suspendedSince = now;
            suspended = true;
            resumeInput = null;
        }

        internal void Resume()
        {
            if (!suspended) return;
            suspended = false;
            ulong now = tick();
            resumeInput = InputTime(now) ?? now;
        }

        internal bool ReturnFromAway()
        {
            ulong now = tick();
            ulong? start = awaySince;
            if (suspendedSince.HasValue && (!start.HasValue || suspendedSince.Value < start.Value)) start = suspendedSince;
            bool result = start.HasValue && now >= start.Value && now - start.Value >= BreakMilliseconds;
            awaySince = null;
            suspendedSince = null;
            resumeInput = null;
            // The unlock input is part of this same return, not another idle break.
            previousInput = now;
            return result;
        }

        internal bool Poll()
        {
            ulong now = tick();
            ulong? current = InputTime(now);
            if (!current.HasValue) { previousInput = null; return false; }
            if (awaySince.HasValue || suspended) return false;
            if (suspendedSince.HasValue)
            {
                if (!resumeInput.HasValue) { resumeInput = current; return false; }
                if (current.Value <= resumeInput.Value) return false;
                bool rested = now >= suspendedSince.Value && now - suspendedSince.Value >= BreakMilliseconds;
                suspendedSince = null;
                resumeInput = null;
                previousInput = current;
                return rested;
            }
            if (!previousInput.HasValue || now < previousInput.Value)
            {
                previousInput = now;
                return false;
            }
            if (current.Value < previousInput.Value) return false;
            if (current.Value == previousInput.Value) return false;
            bool result = current.Value - previousInput.Value >= BreakMilliseconds;
            previousInput = current;
            return result;
        }

        private ulong? InputTime(ulong now)
        {
            uint? input = lastInput();
            if (!input.HasValue) return null;
            ulong age = unchecked((uint)now - input.Value);
            return age <= now ? (ulong?)(now - age) : null;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct LastInputInfo { internal uint Size; internal uint Time; }

        private static uint? ReadLastInput()
        {
            var info = new LastInputInfo { Size = (uint)Marshal.SizeOf(typeof(LastInputInfo)) };
            return GetLastInputInfo(ref info) ? (uint?)info.Time : null;
        }

        [DllImport("user32.dll")]
        private static extern bool GetLastInputInfo(ref LastInputInfo info);

        [DllImport("kernel32.dll")]
        private static extern ulong GetTickCount64();
    }
}
