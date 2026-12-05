from django.urls import path
from . import views

urlpatterns = [
    path('rooms/',                              views.MyChatRoomsView.as_view()),
    path('rooms/get-or-create/',                views.GetOrCreateChatRoomView.as_view()),
    path('rooms/<int:pk>/',                     views.ChatRoomDetailView.as_view()),
    path('rooms/<int:room_id>/messages/',       views.ChatMessagesView.as_view()),
    path('rooms/<int:pk>/complete/',            views.MarkWorkCompletedView.as_view()),
    path('rooms/<int:pk>/review/',              views.LeaveReviewView.as_view()),
    path('users/<int:user_id>/reviews/',        views.UserReviewsView.as_view()),
]