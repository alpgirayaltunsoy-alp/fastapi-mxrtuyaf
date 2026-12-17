import pytesseract
from PySide6.QtCore import QRect, Qt, QThread, Signal, QSettings
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QRubberBand,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from mistake_book.backend_client import (
    analyze_question as analyze_question_via_backend,
    generate_exam as generate_exam_via_backend,
)
from mistake_book.database import Database, FREE_DAILY_LIMIT
from mistake_book.ocr import extract_text
from mistake_book.payments import (
    SubscriptionPollWorker,
    check_subscription,
    create_checkout,
)

DEFAULT_BACKEND_URL = "https://fastapi-example-vgmq.onrender.com"


class CropImageView(QGraphicsView):
    def __init__(self, image_path, parent=None):
        super().__init__(parent)
        scene = QGraphicsScene(self)
        self.setScene(scene)
        self.image_item = QGraphicsPixmapItem(QPixmap(image_path))
        scene.addItem(self.image_item)
        scene.setSceneRect(self.image_item.boundingRect())
        self.setMinimumSize(720, 480)
        self.rubber_band = QRubberBand(QRubberBand.Rectangle, self.viewport())
        self.origin = None
        self.selection = None

    def fit_image(self):
        self.fitInView(self.image_item, Qt.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_image()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.origin = event.position().toPoint()
            self.rubber_band.setGeometry(QRect(self.origin, self.origin))
            self.rubber_band.show()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.origin is not None:
            self.rubber_band.setGeometry(
                QRect(self.origin, event.position().toPoint()).normalized()
            )
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.origin is not None and event.button() == Qt.LeftButton:
            widget_rect = QRect(self.origin, event.position().toPoint()).normalized()
            self.rubber_band.hide()
            self.origin = None
            if widget_rect.width() < 5 or widget_rect.height() < 5:
                self.selection = None
                return
            top_left = self.mapToScene(widget_rect.topLeft())
            bottom_right = self.mapToScene(widget_rect.bottomRight())
            rect = self.image_item.boundingRect()
            left = max(rect.left(), top_left.x())
            top = max(rect.top(), top_left.y())
            right = min(rect.right(), bottom_right.x())
            bottom = min(rect.bottom(), bottom_right.y())
            self.selection = (
                int(left),
                int(top),
                int(right),
                int(bottom),
            )
        else:
            super().mouseReleaseEvent(event)


class CropDialog(QDialog):
    def __init__(self, image_path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sorunun alanını seç")
        self.setMinimumSize(760, 580)
        self.crop_box = None
        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel("Fareyle sorunun çevresini seç veya tüm görseli kullan.")
        )
        self.image_view = CropImageView(image_path)
        layout.addWidget(self.image_view, 1)
        buttons = QHBoxLayout()
        use_crop = QPushButton("Seçili alanı OCR'a aktar")
        use_full = QPushButton("Tüm görseli kullan")
        cancel = QPushButton("İptal")
        use_crop.clicked.connect(self._accept_crop)
        use_full.clicked.connect(self._accept_full)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(use_crop)
        buttons.addWidget(use_full)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)
        self.image_view.fit_image()

    def _accept_crop(self):
        if self.image_view.selection is None:
            QMessageBox.information(
                self, "Alan seçilmedi", "Önce sorunun çevresinde bir alan seçin."
            )
            return
        self.crop_box = self.image_view.selection
        self.accept()

    def _accept_full(self):
        self.crop_box = None
        self.accept()


class AnalysisWorker(QThread):
    completed = Signal(dict)
    failed = Signal(str)

    def __init__(self, backend_url, text, subject, grade):
        super().__init__()
        self.backend_url = backend_url
        self.text = text
        self.subject = subject
        self.grade = grade

    def run(self):
        try:
            self.completed.emit(
                analyze_question_via_backend(
                    self.backend_url, self.text, self.subject, self.grade
                )
            )
        except Exception as error:
            self.failed.emit(str(error))


class ExamWorker(QThread):
    completed = Signal(dict)
    failed = Signal(str)

    def __init__(self, backend_url, subject, grade, topic, question_count):
        super().__init__()
        self.backend_url = backend_url
        self.subject = subject
        self.grade = grade
        self.topic = topic
        self.question_count = question_count

    def run(self):
        try:
            self.completed.emit(
                generate_exam_via_backend(
                    self.backend_url,
                    self.subject,
                    self.grade,
                    self.topic,
                    self.question_count,
                )
            )
        except Exception as error:
            self.failed.emit(str(error))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.database = Database()
        self.settings = QSettings()
        self.subscription_error = ""
        self.setWindowTitle("Akıllı Hata Defteri")
        self.resize(1060, 760)
        self.setMinimumSize(820, 600)
        self.setStyleSheet(
            """
            QWidget { font-size: 14px; }
            QMainWindow, QWidget { background: #f5f7fb; color: #172033; }
            QTabWidget::pane { border: 1px solid #dfe5ef; background: white; }
            QTabBar::tab { padding: 11px 20px; background: #e9edf5; }
            QTabBar::tab:selected { background: white; color: #3256d8; }
            QPushButton { background: #3659d9; color: white; border: 0;
                          border-radius: 6px; padding: 10px 15px; }
            QPushButton:disabled { background: #aab4ca; }
            QLineEdit, QTextEdit, QComboBox {
                background: white; border: 1px solid #d5dce8;
                border-radius: 5px; padding: 8px;
            }
            """
        )
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self._build_analyze_tab()
        self._build_review_tab()
        self._build_mistakes_tab()
        self._build_exam_tab()
        self._build_settings_tab()
        self.refresh_review()
        self.refresh_mistakes()
        self._refresh_usage()
        if self.settings.value("checkout_pending", False, type=bool):
            self._start_subscription_polling()

    def _build_analyze_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        title = QLabel("Çözemediğin soruyu tekrar öğren")
        title.setStyleSheet("font-size: 24px; font-weight: 700;")
        layout.addWidget(title)
        self.usage_label = QLabel()
        layout.addWidget(self.usage_label)

        controls = QHBoxLayout()
        self.subject = QComboBox()
        self.subject.setEditable(True)
        self.subject.addItems(["Matematik", "Türkçe", "Fen Bilimleri", "İngilizce"])
        self.subject.setCurrentText(self.settings.value("subject", "Matematik"))
        self.grade = QComboBox()
        self.grade.setEditable(True)
        self.grade.addItems(
            ["3. sınıf", "4. sınıf", "5. sınıf", "6. sınıf", "7. sınıf",
             "8. sınıf", "LGS", "9. sınıf", "10. sınıf", "11. sınıf",
             "12. sınıf", "YKS", "KPSS", "Yabancı Dil"]
        )
        self.grade.setCurrentText(self.settings.value("grade", "YKS"))
        controls.addWidget(QLabel("Ders"))
        controls.addWidget(self.subject)
        controls.addWidget(QLabel("Sınıf / sınav"))
        controls.addWidget(self.grade)
        layout.addLayout(controls)

        image_row = QHBoxLayout()
        self.image_path = QLineEdit()
        self.image_path.setReadOnly(True)
        self.image_path.setPlaceholderText("İstersen sorunun görselini seç")
        choose_image = QPushButton("Görsel seç ve OCR yap")
        choose_image.clicked.connect(self._choose_image)
        image_row.addWidget(self.image_path, 1)
        image_row.addWidget(choose_image)
        layout.addLayout(image_row)
        layout.addWidget(QLabel("OCR metni (gerekirse düzenleyebilirsin):"))
        self.question_input = QTextEdit()
        self.question_input.setPlaceholderText(
            "Soruyu buraya yapıştır veya görselden metin çıkar..."
        )
        layout.addWidget(self.question_input, 2)

        self.analyze_button = QPushButton("Gemini ile analiz et ve hata defterine ekle")
        self.analyze_button.clicked.connect(self._analyze)
        layout.addWidget(self.analyze_button)
        self.result = QTextEdit()
        self.result.setReadOnly(True)
        self.result.setPlaceholderText(
            "Konu özeti, çözüm ve benzer pratik soru burada görünecek."
        )
        layout.addWidget(self.result, 2)
        self.tabs.addTab(page, "Soru ekle")

    def _build_review_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        heading = QLabel("Aralıklı tekrar")
        heading.setStyleSheet("font-size: 22px; font-weight: 700;")
        layout.addWidget(heading)
        self.review_list = QTextEdit()
        self.review_list.setReadOnly(True)
        layout.addWidget(self.review_list)
        answer_row = QHBoxLayout()
        self.show_answer_button = QPushButton("Cevabı göster")
        self.correct_button = QPushButton("Doğru çözdüm")
        self.wrong_button = QPushButton("Tekrar çalışmalıyım")
        self.show_answer_button.clicked.connect(self._show_review_answer)
        self.correct_button.clicked.connect(lambda: self._record_review(True))
        self.wrong_button.clicked.connect(lambda: self._record_review(False))
        answer_row.addWidget(self.show_answer_button)
        answer_row.addWidget(self.correct_button)
        answer_row.addWidget(self.wrong_button)
        layout.addLayout(answer_row)
        self.tabs.addTab(page, "Tekrar")

    def _build_mistakes_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        heading = QLabel("Hata defterim")
        heading.setStyleSheet("font-size: 22px; font-weight: 700;")
        layout.addWidget(heading)
        self.mistake_list = QTextEdit()
        self.mistake_list.setReadOnly(True)
        layout.addWidget(self.mistake_list)
        self.tabs.addTab(page, "Sorularım")

    def _build_exam_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        heading = QLabel("Pro konu denemesi")
        heading.setStyleSheet("font-size: 22px; font-weight: 700;")
        layout.addWidget(heading)
        layout.addWidget(
            QLabel(
                "Pro ile seçtiğin ders ve konuda 5–20 özgün soru, cevap anahtarı "
                "ve çözümler oluşturup dışa aktar."
            )
        )
        self.exam_topic = QLineEdit()
        self.exam_topic.setPlaceholderText("Örnek: Kesirlerde toplama")
        layout.addWidget(self.exam_topic)
        self.exam_question_count = QComboBox()
        self.exam_question_count.addItems(["5", "10", "15", "20"])
        self.exam_question_count.setCurrentText("10")
        layout.addWidget(QLabel("Soru sayısı"))
        layout.addWidget(self.exam_question_count)
        self.exam_button = QPushButton("Pro denemesi oluştur")
        self.exam_button.clicked.connect(self._generate_exam)
        layout.addWidget(self.exam_button)
        self.exam_result = QTextEdit()
        self.exam_result.setReadOnly(True)
        self.exam_result.setPlaceholderText(
            "Deneme ve cevap anahtarı burada görünecek."
        )
        layout.addWidget(self.exam_result, 1)
        self.export_exam_button = QPushButton("Denemeyi metin dosyası olarak dışa aktar")
        self.export_exam_button.setEnabled(False)
        self.export_exam_button.clicked.connect(self._export_exam)
        layout.addWidget(self.export_exam_button)
        self.tabs.addTab(page, "Deneme (Pro)")

    def _build_settings_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        heading = QLabel("Ayarlar")
        heading.setStyleSheet("font-size: 22px; font-weight: 700;")
        layout.addWidget(heading)
        form = QFormLayout()
        self.email = QLineEdit(self.settings.value("email", ""))
        self.email.setPlaceholderText("Abonelik için e-posta")
        form.addRow("E-posta", self.email)
        saved_backend_url = self.settings.value("backend_url", "")
        if not saved_backend_url or saved_backend_url == "http://127.0.0.1:8000":
            saved_backend_url = DEFAULT_BACKEND_URL
        self.backend_url = QLineEdit(saved_backend_url)
        form.addRow("Ödeme backend adresi", self.backend_url)
        layout.addLayout(form)
        layout.addWidget(
            QLabel(
                "Standart: günde 7 soru analizi. Pro: sınırsız analiz, 5–20 soruluk "
                "konu denemeleri, cevap anahtarı ve çözümleri dışa aktarma."
            )
        )
        save_button = QPushButton("Ayarları kaydet")
        save_button.clicked.connect(self._save_settings)
        layout.addWidget(save_button)
        payment_row = QHBoxLayout()
        self.subscribe_button = QPushButton("Abonelik satın al")
        self.verify_button = QPushButton("Ödemeyi kontrol et")
        self.subscribe_button.clicked.connect(self._start_checkout)
        self.verify_button.clicked.connect(self._verify_subscription)
        payment_row.addWidget(self.subscribe_button)
        payment_row.addWidget(self.verify_button)
        layout.addLayout(payment_row)
        self.subscription_label = QLabel()
        layout.addWidget(self.subscription_label)
        layout.addStretch(1)
        self.tabs.addTab(page, "Ayarlar")
        self._refresh_subscription_label()

    def _save_settings(self):
        self.settings.setValue("email", self.email.text().strip())
        self.settings.setValue("backend_url", self.backend_url.text().strip())
        self.settings.setValue("subject", self.subject.currentText())
        self.settings.setValue("grade", self.grade.currentText())
        QMessageBox.information(self, "Kaydedildi", "Ayarlar kaydedildi.")

    def _choose_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Soru görseli seç",
            "",
            "Görseller (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)",
        )
        if not path:
            return
        dialog = CropDialog(path, self)
        if dialog.exec() != QDialog.Accepted:
            return
        self.image_path.setText(path)
        try:
            self.question_input.setPlainText(extract_text(path, dialog.crop_box))
        except Exception as error:
            QMessageBox.warning(self, "OCR başarısız", str(error))

    def _is_premium(self):
        self.subscription_error = ""
        session_id = self.settings.value("stripe_session_id", "")
        if not session_id:
            return False
        try:
            active = check_subscription(self.backend_url.text().strip(), session_id)
        except Exception as error:
            self.subscription_error = str(error)
            return False
        self.settings.setValue("premium", active)
        return active

    def _refresh_usage(self):
        if self._is_premium():
            self.usage_label.setText("Premium üyelik aktif · sınırsız soru analizi")
        else:
            remaining = max(0, FREE_DAILY_LIMIT - self.database.daily_count())
            status = "Ücretsiz günlük hak: {}/{}".format(
                remaining, FREE_DAILY_LIMIT
            )
            if self.subscription_error:
                status += " · Abonelik doğrulanamadı: " + self.subscription_error
            self.usage_label.setText(status)

    def _analyze(self):
        text = self.question_input.toPlainText().strip()
        if not text:
            QMessageBox.warning(self, "Soru gerekli", "Önce OCR metnini girin.")
            return
        if not self._is_premium() and self.database.daily_count() >= FREE_DAILY_LIMIT:
            detail = (
                "\nAbonelik doğrulanamadı: " + self.subscription_error
                if self.subscription_error
                else ""
            )
            QMessageBox.information(
                self,
                "Günlük sınır doldu",
                "Ücretsiz günlük 7 soru hakkın doldu. Ayarlar bölümünden Premium'a geç."
                + detail,
            )
            return
        self.analyze_button.setEnabled(False)
        self.analyze_button.setText("Analiz ediliyor...")
        self.worker = AnalysisWorker(
            self.backend_url.text().strip(),
            text,
            self.subject.currentText(),
            self.grade.currentText(),
        )
        self.worker.completed.connect(self._analysis_completed)
        self.worker.failed.connect(self._analysis_failed)
        self.worker.start()

    def _analysis_completed(self, result):
        question_text = self.question_input.toPlainText().strip()
        subject = self.subject.currentText().strip()
        grade = self.grade.currentText().strip()
        self.database.add_question(result, question_text, subject, grade)
        self.database.record_analysis()
        self.result.setPlainText(
            "KONU: {topic}\n\nKISA ÖZET\n{summary}\n\nÇÖZÜM\n{solution}"
            "\n\nBENZER PRATİK SORU\n{practice_question}\n\nYANIT\n{practice_answer}"
            .format(**result)
        )
        self.analyze_button.setEnabled(True)
        self.analyze_button.setText("Gemini ile analiz et ve hata defterine ekle")
        self.refresh_review()
        self.refresh_mistakes()
        self._refresh_usage()

    def _analysis_failed(self, message):
        self.analyze_button.setEnabled(True)
        self.analyze_button.setText("Gemini ile analiz et ve hata defterine ekle")
        QMessageBox.critical(self, "Analiz başarısız", message)

    def _generate_exam(self):
        if not self._is_premium():
            QMessageBox.information(
                self,
                "Pro özelliği",
                "Konu denemesi oluşturmak için Pro aboneliği gerekir.",
            )
            self.tabs.setCurrentWidget(self.tabs.widget(4))
            return
        topic = self.exam_topic.text().strip()
        if not topic:
            QMessageBox.warning(self, "Konu gerekli", "Deneme konusunu yazın.")
            return
        self.exam_button.setEnabled(False)
        self.exam_button.setText("Deneme hazırlanıyor...")
        self.export_exam_button.setEnabled(False)
        self.exam_worker = ExamWorker(
            self.backend_url.text().strip(),
            self.subject.currentText(),
            self.grade.currentText(),
            topic,
            int(self.exam_question_count.currentText()),
        )
        self.exam_worker.completed.connect(self._exam_completed)
        self.exam_worker.failed.connect(self._exam_failed)
        self.exam_worker.start()

    def _exam_completed(self, exam):
        self.current_exam = exam
        self.exam_result.setPlainText(self._format_exam(exam))
        self.exam_button.setEnabled(True)
        self.exam_button.setText("Pro denemesi oluştur")
        self.export_exam_button.setEnabled(True)

    def _exam_failed(self, message):
        self.exam_button.setEnabled(True)
        self.exam_button.setText("Pro denemesi oluştur")
        QMessageBox.critical(self, "Deneme oluşturulamadı", message)

    @staticmethod
    def _format_exam(exam):
        lines = [exam["title"], ""]
        for index, question in enumerate(exam["questions"], start=1):
            lines.append("{}. {}".format(index, question["question"]))
            lines.extend(question["options"])
            lines.append("")
        lines.append("CEVAP ANAHTARI VE ÇÖZÜMLER")
        for index, question in enumerate(exam["questions"], start=1):
            lines.append(
                "{}. {} — {}".format(
                    index, question["answer"], question["explanation"]
                )
            )
        return "\n".join(lines)

    def _export_exam(self):
        if not hasattr(self, "current_exam"):
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Denemeyi dışa aktar", "konu-denemesi.txt", "Metin dosyası (*.txt)"
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as output:
                output.write(self._format_exam(self.current_exam))
        except OSError as error:
            QMessageBox.critical(self, "Dışa aktarılamadı", str(error))
            return
        QMessageBox.information(self, "Dışa aktarıldı", "Deneme dosyası kaydedildi.")

    def refresh_review(self):
        self._due = self.database.due_questions()
        if not self._due:
            self.review_list.setPlainText(
                "Bugün tekrar zamanı gelen soru yok. Yeni bir soru ekleyebilirsin."
            )
            for button in (self.show_answer_button, self.correct_button, self.wrong_button):
                button.setEnabled(False)
            return
        for button in (self.show_answer_button, self.correct_button, self.wrong_button):
            button.setEnabled(True)
        self._review_index = 0
        self._show_current_review()

    def _show_current_review(self):
        question = self._due[self._review_index]
        self.review_list.setPlainText(
            "Soru {}/{}\nDers: {} · Konu: {}\n\n{}\n\n"
            "Benzer pratik: {}".format(
                self._review_index + 1,
                len(self._due),
                question["subject"],
                question["topic"],
                question["question_text"],
                question["practice_question"],
            )
        )

    def _show_review_answer(self):
        if not self._due:
            return
        question = self._due[self._review_index]
        self.review_list.append(
            "\n\nÇÖZÜM\n{}\n\nPRATİK SORU YANITI\n{}".format(
                question["solution"], question["practice_answer"]
            )
        )

    def _record_review(self, correct):
        if not self._due:
            return
        question = self._due[self._review_index]
        self.database.record_review(question["id"], correct)
        self._due = self.database.due_questions()
        if not self._due:
            self.refresh_review()
        else:
            self._review_index = 0
            self._show_current_review()
        self.refresh_mistakes()

    def refresh_mistakes(self):
        questions = self.database.list_questions()
        if not questions:
            self.mistake_list.setPlainText("Henüz hata defterine soru eklemedin.")
            return
        lines = []
        for item in questions:
            lines.append(
                "#{id} · {subject} / {grade} · {topic}\n"
                "Tekrar tarihi: {due}\n{question}\n".format(
                    id=item["id"],
                    subject=item["subject"],
                    grade=item["grade"],
                    topic=item["topic"],
                    due=item["next_review_at"][:10],
                    question=item["question_text"],
                )
            )
        self.mistake_list.setPlainText("\n".join(lines))

    def _start_checkout(self):
        email = self.email.text().strip()
        if "@" not in email:
            QMessageBox.warning(self, "E-posta gerekli", "Geçerli bir e-posta girin.")
            return
        try:
            result = create_checkout(self.backend_url.text().strip(), email)
        except Exception as error:
            QMessageBox.critical(self, "Ödeme başlatılamadı", str(error))
            return
        self.settings.setValue("stripe_session_id", result["session_id"])
        if not QDesktopServices.openUrl(result["url"]):
            QMessageBox.warning(
                self, "Tarayıcı açılamadı", "Ödeme adresi: " + result["url"]
            )
        else:
            self.settings.setValue("checkout_pending", True)
            self.subscription_label.setText(
                "Ödeme bekleniyor. Tamamlanınca Pro otomatik açılacak."
            )
            self._start_subscription_polling()

    def _verify_subscription(self):
        session_id = self.settings.value("stripe_session_id", "")
        if not session_id:
            QMessageBox.information(
                self, "Oturum bulunamadı", "Önce abonelik satın almayı başlatın."
            )
            return
        self.settings.setValue("checkout_pending", True)
        self._start_subscription_polling()

    def _start_subscription_polling(self):
        session_id = self.settings.value("stripe_session_id", "")
        if not session_id:
            return
        if hasattr(self, "subscription_worker") and self.subscription_worker.isRunning():
            return
        self.verify_button.setEnabled(False)
        self.subscription_label.setText(
            "Stripe ödemesi doğrulanıyor; onaylanınca Pro otomatik açılacak."
        )
        self.subscription_worker = SubscriptionPollWorker(
            self.backend_url.text().strip(), session_id, parent=self
        )
        self.subscription_worker.activated.connect(self._subscription_activated)
        self.subscription_worker.timed_out.connect(self._subscription_timed_out)
        self.subscription_worker.finished.connect(
            lambda: self.verify_button.setEnabled(True)
        )
        self.subscription_worker.start()

    def _subscription_activated(self):
        self.settings.setValue("premium", True)
        self.settings.setValue("checkout_pending", False)
        self._refresh_subscription_label()
        self._refresh_usage()
        QMessageBox.information(
            self,
            "Ödeme onaylandı",
            "Ödemen Stripe tarafından doğrulandı. Pro özellikleri artık aktif.",
        )

    def _subscription_timed_out(self, error):
        self.settings.setValue("checkout_pending", False)
        self.subscription_label.setText(
            "Ödeme henüz doğrulanamadı. Ödeme tamamlandıysa tekrar kontrol edebilirsin."
        )
        if error:
            QMessageBox.warning(
                self,
                "Ödeme doğrulanamadı",
                "Stripe doğrulaması başarısız oldu: " + error,
            )

    def _refresh_subscription_label(self):
        self.subscription_label.setText(
            "Premium durumu: "
            + ("Aktif" if self.settings.value("premium", False, type=bool) else "Ücretsiz")
        )

    def closeEvent(self, event):
        worker = getattr(self, "subscription_worker", None)
        if worker is not None and worker.isRunning():
            worker.requestInterruption()
            worker.wait(6000)
        super().closeEvent(event)
