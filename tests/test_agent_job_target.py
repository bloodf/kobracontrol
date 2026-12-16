"""The native Send and Print jobs check and deliver in separate callbacks on the job worker."""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import test_edges_plugin as edge

plugin = edge.plugin
A, B = "cloud:101", "cloud:202"


class CheckedTarget(edge.AgentCase):
    def setUp(self):
        super().setUp()
        self.store = plugin.get_store()
        self.store.update({"cloud_enabled": True, "cloud_printer": "101", "print_dialog": False})
        self.agent.host = self.agent.dev_id = A

    def check(self, address=A, cancel=None):
        params = edge._params(project_name="verify_job", filename="check.3mf", dev_ip=address, dev_id=address)
        return self.agent.start_send_gcode_to_sdcard(params, None, cancel, None)

    def send(self, address=A):
        return self.agent.start_send_gcode_to_sdcard(edge._params(dev_ip=address, dev_id=address),
                                                    self.update, None, None)

    def start(self):
        return self.agent.start_local_print(edge._params(dev_ip=A, dev_id=A), self.update, None)

    def switch(self):
        self.store.update({"cloud_printer": "202"})
        self.agent.host = B
        self.assertEqual(plugin.selected_host(), B)

    def test_send_refuses_a_change_since_verification(self):
        self.assertEqual(self.check(), plugin.OK)
        self.svc.ready.assert_called_once_with(A)
        self.switch()
        self.assertEqual(self.send(), plugin.ERR_SG_UPLOAD)
        self.assertIn("printer changed", self.updates[-1][-1])
        self.svc.send_file.assert_not_called()
        self.svc.print_job.assert_not_called()

    def test_print_without_setup_refuses_a_change_since_verification(self):
        self.assertEqual(self.check(), plugin.OK)
        self.switch()
        self.assertEqual(self.start(), plugin.ERR_LP_PUBLISH)
        self.assertIn("printer changed", self.updates[-1][-1])
        self.svc.print_job.assert_not_called()

    def test_changing_the_saved_printer_has_the_same_guard(self):
        saved = [{"id": "a", "name": "Desk", "host": "", "cloud": "101"},
                 {"id": "b", "name": "Shop", "host": "", "cloud": "202"}]
        self.store.update({"printers": saved, "active_printer": "a"})
        self.assertEqual(self.check(), plugin.OK)
        self.store.update({"active_printer": "b"}, select=True)
        self.assertEqual(plugin.selected_host(), B)
        self.assertEqual(self.send(), plugin.ERR_SG_UPLOAD)
        self.svc.send_file.assert_not_called()

    def test_stable_override_and_a_fresh_check_still_follow_settings(self):
        self.assertEqual(self.check(), plugin.OK)
        self.switch()
        self.assertEqual(self.check(), plugin.OK)
        self.svc.ready.assert_called_with(B)
        self.assertEqual(self.start(), plugin.OK)
        self.assertEqual(self.svc.print_job.call_args.args[0], B)
        self.assertEqual(self.send(), plugin.OK)
        self.assertEqual(self.svc.send_file.call_args.args[0], B)

    def test_an_explicit_dialog_choice_can_still_change_the_printer(self):
        self.store.update({"print_dialog": True})
        self.assertEqual(self.check(), plugin.OK)
        self.switch()
        ask = Mock(return_value={"trays": [], "filaments": [], "task": {}, "host": B, "name": "part",
                                 "auto_feed": False, "remember": Mock()})
        self.patch(plugin, "ask_print", ask)
        self.assertEqual(self.start(), plugin.OK)
        ask.assert_called_once()
        self.assertEqual(self.svc.print_job.call_args.args[0], B)

    def test_a_check_for_another_machine_does_not_block_a_separate_send(self):
        self.assertEqual(self.check(), plugin.OK)
        self.switch()
        self.assertEqual(self.send(B), plugin.OK)
        self.assertEqual(self.svc.send_file.call_args.args[0], B)

    def test_verify_keeps_the_target_it_actually_contacted(self):
        self.svc.ready.side_effect = lambda host: self.switch()
        self.assertEqual(self.check(), plugin.OK)
        self.svc.ready.assert_called_once_with(A)
        self.assertEqual(self.send(), plugin.ERR_SG_UPLOAD)
        self.svc.send_file.assert_not_called()

    def test_cancel_before_verification_avoids_contact_and_leaves_no_check(self):
        self.assertEqual(self.check(cancel=lambda: True), plugin.ERR_CANCELED)
        self.svc.ready.assert_not_called()
        self.switch()
        self.assertEqual(self.send(), plugin.OK)
        self.assertEqual(self.svc.send_file.call_args.args[0], B)

    def test_cancel_while_verifying_does_not_arm_a_later_job(self):
        self.assertEqual(self.check(cancel=lambda: self.svc.ready.called), plugin.ERR_CANCELED)
        self.svc.ready.assert_called_once_with(A)
        self.switch()
        self.assertEqual(self.start(), plugin.OK)
        self.assertEqual(self.svc.print_job.call_args.args[0], B)

    def test_cancelled_verification_is_not_a_connection_failure(self):
        self.svc.ready.side_effect = plugin.kobra.Cancelled("cancelled")
        self.assertEqual(self.check(), plugin.ERR_CANCELED)
        self.svc.send_file.assert_not_called()
        self.svc.print_job.assert_not_called()

    def test_cancel_consumes_the_check(self):
        self.assertEqual(self.check(), plugin.OK)
        self.switch()
        params = edge._params(dev_ip=A, dev_id=A)
        self.assertEqual(self.agent.start_local_print(params, self.update, lambda: True), plugin.ERR_CANCELED)
        self.svc.print_job.assert_not_called()
        self.assertEqual(self.start(), plugin.OK)
        self.assertEqual(self.svc.print_job.call_args.args[0], B)

    def test_failed_new_check_does_not_keep_an_older_verification(self):
        self.assertEqual(self.check(), plugin.OK)
        self.switch()
        self.svc.ready.side_effect = OSError("offline")
        self.assertEqual(self.check(), plugin.ERR_CONNECT)
        self.svc.send_file.assert_not_called()
        self.svc.print_job.assert_not_called()
        self.svc.ready.side_effect = None
        self.assertEqual(self.send(), plugin.OK)
        self.assertEqual(self.svc.send_file.call_args.args[0], B)

    def test_job_workers_cannot_replace_each_others_check(self):
        with ThreadPoolExecutor(max_workers=1) as worker:
            self.assertEqual(self.check(), plugin.OK)
            self.switch()
            self.assertEqual(worker.submit(self.check).result(3), plugin.OK)
            self.assertEqual(self.send(), plugin.ERR_SG_UPLOAD)
            self.assertEqual(worker.submit(self.send).result(3), plugin.OK)
        self.svc.send_file.assert_called_once()
        self.assertEqual(self.svc.send_file.call_args.args[0], B)
