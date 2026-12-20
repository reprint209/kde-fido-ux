#include "IdentitiesModel.h"
#include "QuickAuthDialog.h"

#include <KLocalizedString>
#include <QAccessible>
#include <QApplication>
#include <QDir>
#include <QIcon>
#include <QQuickWindow>
#include <QSignalSpy>
#include <QTest>
#include <QtQml>

namespace
{
const auto action = QStringLiteral("Authorize the isolated dialog test");
const auto pin = QStringLiteral("Please enter the PIN: ");
const auto touch = QStringLiteral("Please touch the FIDO authenticator.");
const auto password = QStringLiteral("Password: ");
const auto pinAnswer = QStringLiteral("123456");
const auto passwordAnswer = QStringLiteral("fixture-password");

QAccessibleInterface *findAccessible(QAccessibleInterface *node, QAccessible::Role role, const QString &name)
{
    if (!node) {
        return nullptr;
    }
    if (node->role() == role && !node->state().invisible) {
        const bool button = role == QAccessible::Button;
        if (name.isNull() || node->text(QAccessible::Name) == name || (button && node->object() && node->object()->property("text").toString() == name)) {
            return node;
        }
    }
    for (int i = 0; i < node->childCount(); ++i) {
        if (auto match = findAccessible(node->child(i), role, name)) {
            return match;
        }
    }
    return nullptr;
}

class Fixture
{
public:
    Fixture()
        : dialog(QStringLiteral("org.kde.polkit.dialog-test"),
                 action,
                 {},
                 {PolkitQt1::UnixUserIdentity(uid_t{65534}), PolkitQt1::UnixUserIdentity(uid_t{0})})
        , window(static_cast<QQuickWindow *>(dialog.windowHandle()))
    {
        QObject::connect(&dialog, &QuickAuthDialog::okClicked, &dialog, [this] {
            ++responses;
            lastResponse = dialog.password();
        });
        QObject::connect(&dialog, &QuickAuthDialog::rejected, &dialog, [this] {
            ++cancellations;
            dialog.hide();
        });
        QObject::connect(&dialog, &QuickAuthDialog::userSelected, &dialog, [this] {
            ++identityChanges;
        });
        dialog.show();
    }

    QAccessibleInterface *accessible(QAccessible::Role role, const QString &name = {}) const
    {
        return findAccessible(QAccessible::queryAccessibleInterface(window), role, name);
    }

    QAccessibleInterface *entry() const
    {
        return accessible(QAccessible::EditableText);
    }

    bool fitsInWindow(QAccessible::Role role, const QString &name = {}) const
    {
        const auto control = accessible(role, name);
        const QRect client(window->mapToGlobal(QPoint()), window->size());
        return control && !control->rect().isEmpty() && client.contains(control->rect());
    }

    void type(const QString &answer) const
    {
        for (const auto key : answer) {
            QTest::keyClick(window, key.toLatin1());
        }
    }

    bool click(QAccessible::Role role, const QString &name) const
    {
        const auto control = accessible(role, name);
        if (!control) {
            return false;
        }
        QTest::mouseClick(window, Qt::LeftButton, Qt::NoModifier, window->mapFromGlobal(control->rect().center()));
        return true;
    }

    bool screenshot(const QString &name) const
    {
        QTest::qWait(500); // let the dialog finish layout and banner animations
        const QDir output(qEnvironmentVariable("KDE_POLKIT_SCREENSHOTS"));
        return window->grabWindow().save(output.filePath(name + QStringLiteral(".png")));
    }

    bool activate() const
    {
        if (!QTest::qWaitForWindowExposed(window)) {
            return false;
        }
        window->requestActivate();
        return QTest::qWaitForWindowActive(window);
    }

    QuickAuthDialog dialog;
    QQuickWindow *window;
    int responses = 0;
    int cancellations = 0;
    int identityChanges = 0;
    QString lastResponse;
};
}

class DialogTest : public QObject
{
    Q_OBJECT

private Q_SLOTS:
    void fitsPasswordOnFreshOpens()
    {
        for (const bool requestBeforeShow : {true, false, false}) {
            Fixture fixture;
            if (requestBeforeShow) {
                fixture.dialog.request(password, false);
            }
            QVERIFY(fixture.activate());
            if (!requestBeforeShow) {
                fixture.dialog.request(password, false);
            }

            QTRY_VERIFY(fixture.fitsInWindow(QAccessible::EditableText));
            QTRY_VERIFY(fixture.fitsInWindow(QAccessible::Button, QStringLiteral("OK")));
            QTRY_VERIFY(fixture.fitsInWindow(QAccessible::Button, QStringLiteral("Cancel")));
            QVERIFY(fixture.click(QAccessible::Button, QStringLiteral("Cancel")));
            QTRY_VERIFY(!fixture.window->isVisible());
            QCOMPARE(fixture.cancellations, 1);
        }
    }

    void recoversFromOutdatedWindowSize()
    {
        Fixture fixture;
        const auto ok = QStringLiteral("OK");
        QVERIFY(fixture.activate());
        const auto waitingSize = fixture.window->size();

        fixture.dialog.request(password, false);
        QTRY_VERIFY(waitingSize.height() < fixture.window->height());
        QTRY_VERIFY(fixture.fitsInWindow(QAccessible::Button, ok));

        // Replay the geometry change from a configure sent before the request.
        QSignalSpy heightChanges(fixture.window, &QWindow::heightChanged);
        fixture.window->resize(waitingSize);
        QTRY_VERIFY(!heightChanges.isEmpty());
        QTRY_VERIFY(fixture.fitsInWindow(QAccessible::EditableText));
        QTRY_VERIFY(fixture.fitsInWindow(QAccessible::Button, ok));
    }

    void showsActivePin()
    {
        Fixture fixture;
        QVERIFY(fixture.activate());
        fixture.dialog.request(pin, false);

        QVERIFY(fixture.accessible(QAccessible::Heading, action));
        QTRY_VERIFY(fixture.accessible(QAccessible::StaticText, pin));
        QTRY_VERIFY(fixture.entry() && fixture.entry()->text(QAccessible::Name) == pin);
        QTRY_VERIFY(fixture.entry()->state().focused);
        QVERIFY(fixture.entry()->state().passwordEdit);
        QVERIFY(fixture.accessible(QAccessible::Button, QStringLiteral("Show input")));
        QVERIFY(!fixture.accessible(QAccessible::Button, QStringLiteral("Show Password")));
        QVERIFY(fixture.screenshot(QStringLiteral("pin-empty")));
        fixture.type(pinAnswer);
        QCOMPARE(fixture.entry()->object()->property("displayText").toString().size(), pinAnswer.size());
        QVERIFY(fixture.entry()->object()->property("displayText").toString() != pinAnswer);
        QVERIFY(fixture.accessible(QAccessible::StaticText, pin));
        QCOMPARE(fixture.entry()->text(QAccessible::Name), pin);
        QVERIFY(fixture.entry()->state().passwordEdit);
        QVERIFY(fixture.screenshot(QStringLiteral("pin-typing")));
    }

    void showsNoticeWithFirstRequest()
    {
        Fixture fixture;
        const auto info = QStringLiteral("Use the security key assigned to this account.");
        fixture.dialog.showInfo(info);
        fixture.dialog.request(pin, false);

        QVERIFY(fixture.activate());
        QTRY_VERIFY(fixture.accessible(QAccessible::StaticText, pin));
        QTRY_VERIFY(fixture.fitsInWindow(QAccessible::StaticText, info));
    }

    void answersPinThenPassword()
    {
        Fixture fixture;
        const auto ok = QStringLiteral("OK");
        const auto cancel = QStringLiteral("Cancel");
        QVERIFY(fixture.activate());
        QTest::keyClick(fixture.window, Qt::Key_Return);
        QVERIFY(fixture.click(QAccessible::Button, ok));
        QCOMPARE(fixture.responses, 0);

        fixture.dialog.request(pin, false);
        QTRY_VERIFY(fixture.entry() && fixture.entry()->state().focused);
        fixture.type(pinAnswer);
        QTest::keyClick(fixture.window, Qt::Key_Return);
        QCOMPARE(fixture.responses, 1);
        QVERIFY(fixture.lastResponse == pinAnswer);

        fixture.dialog.showInfo(touch);
        QTRY_VERIFY(fixture.fitsInWindow(QAccessible::StaticText, touch));
        QTRY_VERIFY(fixture.fitsInWindow(QAccessible::Button, cancel));
        QVERIFY(!fixture.accessible(QAccessible::StaticText, pin));
        QVERIFY(!fixture.entry() || fixture.entry()->state().disabled);
        QTest::keyClick(fixture.window, Qt::Key_Return);
        QVERIFY(fixture.click(QAccessible::Button, ok));
        QCOMPARE(fixture.responses, 1);
        QVERIFY(fixture.screenshot(QStringLiteral("touch")));

        fixture.dialog.request(password, false);
        QTRY_VERIFY(fixture.entry() && fixture.entry()->state().focused);
        QTRY_VERIFY(fixture.fitsInWindow(QAccessible::EditableText));
        QTRY_VERIFY(fixture.fitsInWindow(QAccessible::Button, cancel));
        QCOMPARE(fixture.entry()->text(QAccessible::Name), password);
        QVERIFY(fixture.entry()->state().passwordEdit);
        QVERIFY(!fixture.accessible(QAccessible::StaticText, touch));
        QVERIFY(fixture.entry()->object()->property("displayText").toString().isEmpty());

        QKeyEvent repeatedEnter(QEvent::KeyPress, Qt::Key_Return, Qt::NoModifier, {}, true);
        QCoreApplication::sendEvent(fixture.window, &repeatedEnter);
        QCOMPARE(fixture.responses, 1);

        QVERIFY(fixture.screenshot(QStringLiteral("password-fallback")));
        fixture.type(passwordAnswer);
        QVERIFY(fixture.click(QAccessible::Button, ok));
        QCOMPARE(fixture.responses, 2);
        QVERIFY(fixture.lastResponse == passwordAnswer);
    }

    void switchingIdentityAndCancellingDiscardInput()
    {
        Fixture fixture;
        QVERIFY(fixture.activate());
        fixture.dialog.request(pin, false);
        QTRY_VERIFY(fixture.entry() && fixture.entry()->state().focused);
        fixture.type(pinAnswer);
        QVERIFY(fixture.click(QAccessible::Button, QStringLiteral("Show input")));
        QTRY_VERIFY(!fixture.entry()->state().passwordEdit);
        fixture.dialog.showInfo(touch);
        QTRY_VERIFY(fixture.accessible(QAccessible::StaticText, touch));

        QVERIFY(fixture.click(QAccessible::Button, QStringLiteral("Switch…")));
        QTest::keyClick(fixture.window, Qt::Key_Down);
        QTest::keyClick(fixture.window, Qt::Key_Down);
        QTest::keyClick(fixture.window, Qt::Key_Return);
        QTRY_COMPARE(fixture.identityChanges, 1);
        QCOMPARE(fixture.dialog.adminUserSelected().toString(), QStringLiteral("unix-user:root"));
        QVERIFY(!fixture.accessible(QAccessible::StaticText, touch));
        QVERIFY(!fixture.accessible(QAccessible::StaticText, pin));
        QTest::keyClick(fixture.window, Qt::Key_Return);
        QCOMPARE(fixture.responses, 0);

        fixture.dialog.request(password, false);
        QTRY_VERIFY(fixture.entry() && fixture.entry()->state().focused);
        QVERIFY(fixture.entry()->state().passwordEdit);
        QVERIFY(fixture.entry()->object()->property("displayText").toString().isEmpty());
        fixture.type(passwordAnswer);
        QTest::keyClick(fixture.window, Qt::Key_Escape);
        QTRY_VERIFY(!fixture.window->isVisible());
        QCOMPARE(fixture.cancellations, 1);
        QCOMPARE(fixture.responses, 0);

        fixture.dialog.show();
        QVERIFY(fixture.activate());
        QVERIFY(!fixture.entry());
        fixture.window->close();
        QTRY_VERIFY(!fixture.window->isVisible());
        QCOMPARE(fixture.cancellations, 2);
        QCOMPARE(fixture.responses, 0);
    }

    void replacementClearsErrorFromPreviousRequest()
    {
        Fixture fixture;
        const auto error = QStringLiteral("The security key is unavailable.");
        QVERIFY(fixture.activate());
        fixture.dialog.request(pin, false);
        QTRY_VERIFY(fixture.entry() && fixture.entry()->state().focused);
        fixture.type(pinAnswer);
        QTest::keyClick(fixture.window, Qt::Key_Return);
        QCOMPARE(fixture.responses, 1);
        fixture.dialog.showError(error);
        QTRY_VERIFY(fixture.accessible(QAccessible::StaticText, error));

        fixture.dialog.request(password, false);
        QTRY_VERIFY(fixture.entry() && fixture.entry()->text(QAccessible::Name) == password);
        QTRY_VERIFY(!fixture.accessible(QAccessible::StaticText, error));
    }

    void retriesPasswordWithErrorAndFreshInput()
    {
        Fixture fixture;
        const auto error = QStringLiteral("Incorrect response from fixture.");
        QVERIFY(fixture.activate());
        fixture.dialog.request(password, false);
        QTRY_VERIFY(fixture.entry() && fixture.entry()->state().focused);
        QCOMPARE(fixture.entry()->text(QAccessible::Name), password);
        QVERIFY(fixture.entry()->state().passwordEdit);
        QVERIFY(fixture.screenshot(QStringLiteral("password-only")));
        fixture.type(passwordAnswer);
        QVERIFY(fixture.click(QAccessible::Button, QStringLiteral("Show input")));
        QTRY_VERIFY(!fixture.entry()->state().passwordEdit);
        QTest::keyClick(fixture.window, Qt::Key_Return);
        QCOMPARE(fixture.responses, 1);
        QVERIFY(fixture.lastResponse == passwordAnswer);

        fixture.dialog.showError(error);
        fixture.dialog.authenticationFailure();
        fixture.dialog.request(password, false);
        QTRY_VERIFY(fixture.entry() && fixture.entry()->state().focused && !fixture.entry()->state().disabled);
        QVERIFY(fixture.accessible(QAccessible::StaticText, error));
        QVERIFY(fixture.entry()->state().passwordEdit);
        QVERIFY(fixture.entry()->object()->property("displayText").toString().isEmpty());
        QVERIFY(fixture.screenshot(QStringLiteral("password-retry")));
        fixture.type(passwordAnswer);
        QTest::keyClick(fixture.window, Qt::Key_Return);
        QCOMPARE(fixture.responses, 2);
        QVERIFY(!fixture.accessible(QAccessible::StaticText, error));

        fixture.dialog.authenticationFailure();
        fixture.dialog.request(password, false);
        QTRY_VERIFY(fixture.entry() && fixture.entry()->state().focused && !fixture.entry()->state().disabled);
        QVERIFY(fixture.accessible(QAccessible::StaticText, QStringLiteral("Authentication failure, please try again.")));
    }

    void showsLiteralPromptAndHonorsEcho()
    {
        Fixture fixture;
        const auto unfamiliar = QStringLiteral("Clé — <b>秘密</b> : ");
        QVERIFY(fixture.activate());
        fixture.dialog.request(unfamiliar, false);
        QTRY_VERIFY(fixture.accessible(QAccessible::StaticText, unfamiliar));
        QCOMPARE(fixture.accessible(QAccessible::StaticText, unfamiliar)->object()->property("textFormat").toInt(), int(Qt::PlainText));
        QTRY_VERIFY(fixture.entry() && fixture.entry()->state().focused);
        QCOMPARE(fixture.entry()->text(QAccessible::Name), unfamiliar);
        QVERIFY(fixture.entry()->state().passwordEdit);
        fixture.type(pinAnswer);
        QVERIFY(fixture.click(QAccessible::Button, QStringLiteral("Show input")));
        QTRY_VERIFY(!fixture.entry()->state().passwordEdit);

        fixture.dialog.request(QStringLiteral("  "), false);
        QTRY_VERIFY(fixture.entry() && fixture.entry()->state().focused);
        QCOMPARE(fixture.entry()->text(QAccessible::Name), QStringLiteral("Password:"));
        QVERIFY(fixture.entry()->object()->property("displayText").toString().isEmpty());
        QVERIFY(fixture.entry()->state().passwordEdit);
        QCOMPARE(fixture.responses, 0);

        fixture.dialog.request({}, true);
        QTRY_VERIFY(fixture.entry() && fixture.entry()->state().focused);
        QCOMPARE(fixture.entry()->text(QAccessible::Name), QStringLiteral("Response:"));
        QVERIFY(!fixture.entry()->state().passwordEdit);
        QTest::keyClick(fixture.window, Qt::Key_Return);
        QCOMPARE(fixture.responses, 1);
        QVERIFY(fixture.lastResponse.isEmpty());
    }

    void legacyMobileAcceptsRequests()
    {
        if (qEnvironmentVariable("PLASMA_PLATFORM") != QStringLiteral("phone")) {
            QSKIP("Mobile bridge smoke test only");
        }
        Fixture fixture;
        QVERIFY(fixture.activate());
        QTRY_VERIFY(fixture.entry() && fixture.entry()->state().focused);
        fixture.type(pinAnswer);
        fixture.dialog.request(password, false);
        QVERIFY(!fixture.entry()->object()->property("displayText").toString().isEmpty());
        QTRY_VERIFY(fixture.entry()->object()->property("displayText").toString().isEmpty());
        QTRY_VERIFY(fixture.entry()->state().focused);
        fixture.type(passwordAnswer);
        QTest::keyClick(fixture.window, Qt::Key_Return);
        QCOMPARE(fixture.responses, 1);
        QVERIFY(fixture.lastResponse == passwordAnswer);

        const auto failure = QStringLiteral("Authentication failure, please try again.");
        fixture.dialog.authenticationFailure();
        QVERIFY(!fixture.accessible(QAccessible::StaticText, failure));
        QTRY_VERIFY(fixture.accessible(QAccessible::StaticText, failure));
        QTRY_VERIFY(fixture.entry() && !fixture.entry()->state().disabled);
    }

    void observeStock()
    {
        if (qEnvironmentVariable("KDE_POLKIT_VARIANT") != QStringLiteral("stock")) {
            QSKIP("Stock baseline only");
        }
        Fixture fixture;
        QVERIFY(fixture.activate());
        fixture.dialog.request(pin, false);
        QTRY_VERIFY(fixture.entry() && fixture.entry()->state().focused);
        QCOMPARE(fixture.entry()->object()->property("placeholderText").toString(), QStringLiteral("Password…"));
        QVERIFY(!fixture.accessible(QAccessible::StaticText, pin));
        QVERIFY(fixture.screenshot(QStringLiteral("pin-empty")));
        fixture.type(pinAnswer);
        QVERIFY(fixture.screenshot(QStringLiteral("pin-typing")));
        QTest::keyClick(fixture.window, Qt::Key_Return);
        QCOMPARE(fixture.responses, 1);
        QVERIFY(fixture.lastResponse == pinAnswer);
        fixture.dialog.showInfo(touch);
        QVERIFY(fixture.screenshot(QStringLiteral("touch")));
        fixture.dialog.request(password, false);
        QTRY_VERIFY(fixture.entry() && !fixture.entry()->state().disabled);
        QVERIFY(fixture.accessible(QAccessible::StaticText, touch));
        QVERIFY(fixture.screenshot(QStringLiteral("password-fallback")));
    }
};

int main(int argc, char **argv)
{
    QApplication app(argc, argv);
    QIcon::setThemeName(QStringLiteral("breeze"));
    KLocalizedString::setApplicationDomain(QByteArrayLiteral("polkit-kde-authentication-agent-1"));
    qmlRegisterType<IdentitiesModel>("org.kde.polkitkde", 1, 0, "IdentitiesModel");
    DialogTest test;
    return QTest::qExec(&test, argc, argv);
}

#include "dialog-test.moc"
