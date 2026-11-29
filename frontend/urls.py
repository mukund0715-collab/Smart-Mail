from django.urls import path
from . import views

urlpatterns = [
    path("login/", views.custom_login_view, name="login"),
    path("logout/", views.custom_logout_view, name="logout"),
    path("", views.dashboard, name="dashboard"),
    path("tasks/", views.tasks_manager_view, name="tasks-manager"),
    path("emails/<int:pk>/", views.email_detail, name="email-detail"),
    path("emails/<int:email_id>/reply/", views.update_reply, name="update_reply"),
    path("emails/<int:email_id>/generate/", views.trigger_generate_reply, name="trigger-generate-reply"),
    path("actions/<int:action_id>/toggle/", views.toggle_action_item, name="toggle-action"),
    path("actions/create/", views.create_manual_task, name="create-task"),
    path("actions/<int:action_id>/delete/", views.delete_action_item, name="delete-action"),
    path("fetch-now/", views.fetch_now, name="fetch-now"),
    path("emails/<int:email_id>/delete/", views.delete_email, name="delete-email"),
    path("reclassify-pending/", views.reclassify_pending, name="reclassify-pending"),
    path("emails/<int:email_id>/send/", views.send_reply_email, name="send-reply"),
    path("emails/<int:email_id>/not-spam/", views.remove_from_spam, name="remove-from-spam"),
]