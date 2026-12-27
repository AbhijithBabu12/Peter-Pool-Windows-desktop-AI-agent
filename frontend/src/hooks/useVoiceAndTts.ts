import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { getBridge, type SpeechRecognitionLike, type VoicePreset } from '../types/app';

export interface UseVoiceAndTtsOptions {
  transparentMode: boolean;
  onSpeechError?: (msg: string) => void;
  onSetInput?: (val: string) => void;
  onSubmitVoiceText?: (text: string, forceSpeak?: boolean) => void;
}

export function useVoiceAndTts({
  transparentMode,
  onSetInput,
  onSubmitVoiceText,
}: UseVoiceAndTtsOptions) {
  const [voiceOutput, setVoiceOutput] = useState(false);
  const [wakeEnabled, setWakeEnabled] = useState(false);
  const [voicePresets, setVoicePresets] = useState<VoicePreset[]>([
    { id: 'en-US-AndrewNeural', label: 'Andrew — Natural Male (US)', style: 'Natural Assistant' },
    { id: 'en-GB-OliverNeural', label: 'Oliver — British Male (UK)', style: 'Jarvis / Butler' },
    { id: 'en-US-ChristopherNeural', label: 'Christopher — Deep Male (US)', style: 'Deep Narrator' },
    { id: 'en-US-AriaNeural', label: 'Aria — Expressive Female (US)', style: 'Dynamic' },
    { id: 'en-IN-PrabhatNeural', label: 'Prabhat — Indian Male (IN)', style: 'Natural IN' },
  ]);
  const [ttsVoice, setTtsVoice] = useState<string>(() => {
    try {
      return localStorage.getItem('pp_tts_voice') || 'en-US-AndrewNeural';
    } catch {
      return 'en-US-AndrewNeural';
    }
  });
  const [inputDevices, setInputDevices] = useState<Array<{ id: string; label: string }>>([]);
  const [inputDevice, setInputDevice] = useState<string>(() => {
    try {
      return localStorage.getItem('pp_input_device') || '';
    } catch {
      return '';
    }
  });
  const [speakingId, setSpeakingId] = useState<string | null>(null);
  const [listening, setListening] = useState(false);
  const [voiceProcessing, setVoiceProcessing] = useState(false);
  const [voiceStageMsg, setVoiceStageMsg] = useState('');
  const [voiceError, setVoiceError] = useState<string | null>(null);

  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const ttsAudioRef = useRef<HTMLAudioElement | null>(null);
  const ttsAudioUrlRef = useRef<string | null>(null);
  const ttsAbortRef = useRef<AbortController | null>(null);

  const stopSpeaking = useCallback(() => {
    ttsAbortRef.current?.abort();
    ttsAbortRef.current = null;
    if (ttsAudioRef.current) {
      try {
        ttsAudioRef.current.pause();
        ttsAudioRef.current.src = '';
      } catch {
        // ignore
      }
      ttsAudioRef.current = null;
    }
    if (ttsAudioUrlRef.current) {
      URL.revokeObjectURL(ttsAudioUrlRef.current);
      ttsAudioUrlRef.current = null;
    }
    void getBridge()?.stop_speaking_native?.();
    if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
      window.speechSynthesis.cancel();
    }
    setSpeakingId(null);
  }, []);

  const speakBrowserFallback = useCallback((text: string, msgId: string) => {
    if (typeof window === 'undefined' || !('speechSynthesis' in window)) {
      setSpeakingId(null);
      return;
    }
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.rate = 1.02;
    utterance.onend = () => {
      setSpeakingId(prev => (prev === msgId ? null : prev));
    };
    utterance.onerror = () => {
      setSpeakingId(prev => (prev === msgId ? null : prev));
    };
    setSpeakingId(msgId);
    window.speechSynthesis.speak(utterance);
  }, []);

  const speakText = useCallback(
    (text: string, msgId = '__tts__') => {
      if (!text.trim()) return;
      if (speakingId === msgId) {
        stopSpeaking();
        return;
      }
      stopSpeaking();

      const bridge = getBridge();
      if (bridge?.speak_native) {
        setSpeakingId(msgId);
        void bridge
          .speak_native(text, msgId)
          .then(res => {
            if (res && res.speaking === false) {
              setSpeakingId(prev => (prev === msgId ? null : prev));
            }
          })
          .catch(() => {
            setSpeakingId(prev => (prev === msgId ? null : prev));
          });
        return;
      }

      const controller = new AbortController();
      ttsAbortRef.current = controller;
      setSpeakingId(msgId);
      void fetch('/voice/speak', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, voice: ttsVoice }),
        signal: controller.signal,
      })
        .then(async resp => {
          if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
          return resp.blob();
        })
        .then(blob => {
          if (controller.signal.aborted) return;
          const url = URL.createObjectURL(blob);
          ttsAudioUrlRef.current = url;
          const audio = new Audio(url);
          ttsAudioRef.current = audio;
          audio.onended = () => {
            URL.revokeObjectURL(url);
            if (ttsAudioUrlRef.current === url) ttsAudioUrlRef.current = null;
            if (ttsAudioRef.current === audio) ttsAudioRef.current = null;
            setSpeakingId(prev => (prev === msgId ? null : prev));
          };
          audio.onerror = () => {
            URL.revokeObjectURL(url);
            if (ttsAudioUrlRef.current === url) ttsAudioUrlRef.current = null;
            if (ttsAudioRef.current === audio) ttsAudioRef.current = null;
            speakBrowserFallback(text, msgId);
          };
          return audio.play();
        })
        .catch(err => {
          if (err instanceof DOMException && err.name === 'AbortError') return;
          speakBrowserFallback(text, msgId);
        });
    },
    [speakBrowserFallback, speakingId, stopSpeaking, ttsVoice],
  );

  const handleVoiceChange = useCallback((nextVoice: string) => {
    setTtsVoice(nextVoice);
    try {
      localStorage.setItem('pp_tts_voice', nextVoice);
    } catch {
      // ignore storage failure
    }
    void getBridge()?.set_tts_voice?.(nextVoice);
  }, []);

  const handleInputDeviceChange = useCallback((nextDev: string) => {
    setInputDevice(nextDev);
    try {
      localStorage.setItem('pp_input_device', nextDev);
    } catch {
      // ignore storage failure
    }
    void getBridge()?.set_input_device?.(nextDev);
  }, []);

  const handleToggleWakeWord = useCallback(() => {
    const bridge = getBridge();
    if (!bridge?.toggle_wake_word) return;
    setVoiceError(null);
    void bridge.toggle_wake_word().then(res => {
      if (typeof res?.wake_enabled === 'boolean') {
        setWakeEnabled(res.wake_enabled);
      }
      if (res?.error) setVoiceError(res.error);
    });
  }, []);

  const toggleVoiceInput = useCallback(() => {
    setVoiceError(null);
    stopSpeaking();
    const bridge = getBridge();
    if (listening) {
      recognitionRef.current?.stop();
      if (transparentMode && bridge?.toggle_native_voice) {
        void bridge.toggle_native_voice();
      }
      setListening(false);
      return;
    }

    const win = window as unknown as {
      SpeechRecognition?: new () => SpeechRecognitionLike;
      webkitSpeechRecognition?: new () => SpeechRecognitionLike;
    };
    const SpeechRec = win.SpeechRecognition ?? win.webkitSpeechRecognition;

    if ((transparentMode || !SpeechRec) && bridge?.toggle_native_voice) {
      void bridge.toggle_native_voice().then(res => {
        if (res?.error) {
          setVoiceError(res.error);
          setListening(false);
        } else {
          setListening(Boolean(res?.recording));
        }
      });
      return;
    }

    if (!SpeechRec) {
      setVoiceError('Speech recognition requires Edge or Chrome.');
      return;
    }

    const recognition = new SpeechRec();
    recognition.lang = 'en-US';
    recognition.interimResults = true;
    recognition.continuous = false;

    let finalTranscript = '';
    recognition.onresult = event => {
      let combined = '';
      for (let i = 0; i < event.results.length; i += 1) {
        const result = event.results[i];
        combined += result[0]?.transcript ?? '';
        if (result.isFinal) finalTranscript = combined;
      }
      onSetInput?.(combined);
    };
    recognition.onerror = event => {
      setVoiceError(`Mic error: ${event.error}`);
      setListening(false);
    };
    recognition.onend = () => {
      setListening(false);
      const spoken = finalTranscript.trim();
      if (spoken) onSubmitVoiceText?.(spoken);
    };

    recognitionRef.current = recognition;
    setListening(true);
    recognition.start();
  }, [listening, onSetInput, onSubmitVoiceText, stopSpeaking, transparentMode]);

  const toggleVoiceOutput = useCallback(() => {
    setVoiceOutput(prev => {
      const next = !prev;
      void getBridge()?.set_voice_output_pref?.(next);
      if (!next) stopSpeaking();
      return next;
    });
  }, [stopSpeaking]);

  // Sync voice presets, input devices, and wake prefs on mount
  useEffect(() => {
    void api.listVoicePresets().then(res => {
      if (res.voices?.length) setVoicePresets(res.voices);
      let saved = '';
      try {
        saved = localStorage.getItem('pp_tts_voice') || '';
      } catch {
        saved = '';
      }
      const chosen = saved || res.default_voice;
      if (chosen) {
        setTtsVoice(chosen);
        void getBridge()?.set_tts_voice?.(chosen);
      }
    }).catch(() => {});

    const bridge = getBridge();
    if (!bridge?.get_voice_prefs) return;
    void bridge.list_input_devices?.().then(devs => {
      if (Array.isArray(devs) && devs.length > 0) setInputDevices(devs);
    });
    let savedMic = '';
    try {
      savedMic = localStorage.getItem('pp_input_device') || '';
    } catch {
      savedMic = '';
    }
    if (savedMic) {
      void bridge.set_input_device?.(savedMic);
    }
    void bridge.get_voice_prefs().then(prefs => {
      if (typeof prefs?.wake_enabled === 'boolean') {
        setWakeEnabled(prefs.wake_enabled);
      }
      let saved = '';
      try {
        saved = localStorage.getItem('pp_tts_voice') || '';
      } catch {
        saved = '';
      }
      if (saved) {
        void bridge.set_tts_voice?.(saved);
      } else if (prefs?.tts_voice) {
        setTtsVoice(prefs.tts_voice);
      }
    });
  }, []);

  return {
    voiceOutput,
    wakeEnabled,
    setWakeEnabled,
    voicePresets,
    ttsVoice,
    inputDevices,
    inputDevice,
    speakingId,
    setSpeakingId,
    listening,
    setListening,
    voiceProcessing,
    setVoiceProcessing,
    voiceStageMsg,
    setVoiceStageMsg,
    voiceError,
    setVoiceError,
    recognitionRef,
    stopSpeaking,
    speakText,
    handleVoiceChange,
    handleInputDeviceChange,
    handleToggleWakeWord,
    toggleVoiceInput,
    toggleVoiceOutput,
  };
}
