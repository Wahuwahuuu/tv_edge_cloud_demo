import AVFoundation
import Speech

/// Only start capture from a deliberate microphone press. Never fall back to
/// network dictation, install language packs, or save the microphone stream.
final class LocalSpeech {
    var report: ((String, String) -> Void)?
    private let recognizer = SFSpeechRecognizer(locale: Locale(identifier: "zh-CN"))
    private var engine: AVAudioEngine?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var timer: Timer?
    private var generation = 0
    private var text = ""

    func start() {
        cancel()
        guard let recognizer = recognizer, recognizer.supportsOnDeviceRecognition else {
            report?("error", "本机没有可用的离线中文识别，请用键盘输入。")
            return
        }
        let current = generation
        report?("listening", "")
        SFSpeechRecognizer.requestAuthorization { [weak self] state in
            DispatchQueue.main.async {
                guard let self = self, current == self.generation else { return }
                guard state == .authorized else {
                    self.report?("error", "没有语音识别权限，可继续用键盘输入。")
                    return
                }
                AVCaptureDevice.requestAccess(for: .audio) { granted in
                    DispatchQueue.main.async {
                        if current != self.generation { return }
                        guard granted else {
                            self.report?("error", "没有麦克风权限，可继续用键盘输入。")
                            return
                        }
                        self.capture(recognizer, current: current)
                    }
                }
            }
        }
    }

    private func capture(_ recognizer: SFSpeechRecognizer, current: Int) {
        let engine = AVAudioEngine()
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.requiresOnDeviceRecognition = true
        request.shouldReportPartialResults = true
        request.taskHint = .confirmation
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.channelCount > 0, format.sampleRate > 0 else {
            report?("error", "未找到可用的麦克风。")
            return
        }
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            request.append(buffer)
        }
        self.engine = engine
        self.request = request
        task = recognizer.recognitionTask(with: request) { [weak self] result, error in
            DispatchQueue.main.async {
                guard let self = self, current == self.generation else { return }
                if let result = result {
                    self.text = result.bestTranscription.formattedString
                    if result.isFinal { self.stop(); return }
                    self.report?("partial", self.text)
                    self.finishAfter(1.6)
                } else if error != nil {
                    self.cancel()
                    self.report?("error", "本机语音识别未完成，请重试或使用键盘。")
                }
            }
        }
        do {
            engine.prepare()
            try engine.start()
            finishAfter(10)
        } catch {
            cancel()
            report?("error", "麦克风不可用，请改用键盘输入。")
        }
    }

    private func finishAfter(_ seconds: TimeInterval) {
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: seconds, repeats: false) { [weak self] _ in
            self?.stop()
        }
    }

    func stop() {
        let result = text
        cancel()
        if result.isEmpty { report?("error", "没有听清，请再试一次。") }
        else { report?("final", result) }
    }

    func cancel() {
        generation += 1
        timer?.invalidate()
        engine?.stop()
        engine?.inputNode.removeTap(onBus: 0)
        request?.endAudio()
        task?.cancel()
        engine = nil
        request = nil
        task = nil
        text = ""
    }
}
