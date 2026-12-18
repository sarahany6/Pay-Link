# The 8 hard cases and the test for each

Test paths are under app/modules/ unless they start with tests/.

| # | Hard case | Automated test |
| --- | --- | --- |
| 1 | Same payment sent twice | payment_processing/tests/routes/test_payment_routes.py::test_same_key_twice_returns_the_first_payment_without_paying_again |
| 2 | ElectroCo takes 12 seconds | payment_processing/tests/routes/test_payment_routes.py::test_biller_timeout_gives_202_unknown_with_the_money_held |
| 3 | AquaCo refuses with an error code | payment_processing/tests/routes/test_payment_routes.py::test_biller_refusal_gives_422_with_the_reason_and_the_money_back and payment_processing/tests/routes/test_payment_wiring.py::test_a_refunded_payment_is_told_as_failed_with_its_reason |
| 4 | Two payments from one wallet at the same moment | payment_processing/tests/routes/test_payment_routes_concurrency.py::test_two_payments_at_the_same_moment_one_201_completed_one_422_rejected |
| 5 | SMS provider down when a payment completes | tests/hardcases/test_hc5_sms_down.py::test_hc5_sms_down_the_payment_completes_and_both_notifications_are_saved_as_undelivered (the payment completes; the SMS and the Push are each saved in the notifications table as Undelivered after 3 attempts) |
| 6 | TopUpNet calls back twice with success | payment_processing/tests/pay_flow/test_pay_bill_callbacks.py::test_second_success_callback_is_ignored_and_logged |
| 7 | Settlement file lists a payment PayLink has as Failed | reconciliation/tests/test_reconcile.py::test_hard_case_7_success_for_a_failed_payment_is_flagged_for_support |
| 8 | A new biller must be added | tests/hardcases/test_hc8_new_biller.py |