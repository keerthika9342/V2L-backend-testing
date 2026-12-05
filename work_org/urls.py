from django.urls import path
from . import views

urlpatterns = [
    # ── Skill categories (admin manages) ──────────────────────────────────
    path('skill-categories/',           views.SkillCategoryListCreateView.as_view()),
    path('skill-categories/<int:pk>/',  views.SkillCategoryDetailView.as_view()),

    # ── User skills ────────────────────────────────────────────────────────
    path('my-skills/',                  views.MySkillsView.as_view()),
    path('my-skills/<int:pk>/',         views.MySkillDeleteView.as_view()),
    path('skills/search/',              views.SkillSearchView.as_view()),

    # ── Org categories (admin manages) ────────────────────────────────────
    path('org-categories/',             views.OrgCategoryListCreateView.as_view()),
    path('org-categories/<int:pk>/',    views.OrgCategoryDetailView.as_view()),

    # ── Organisations ──────────────────────────────────────────────────────
    path('organisations/',              views.OrganisationListCreateView.as_view()),
    path('organisations/pending/',      views.PendingOrgApprovalsView.as_view()),
    path('my-organisations/',           views.MyOrganisationsView.as_view()),
    path('organisations/<int:pk>/',     views.OrganisationDetailView.as_view()),
    path('organisations/<int:pk>/approve/', views.OrgApproveView.as_view()),
    path('organisations/<int:pk>/reject/',  views.OrgRejectView.as_view()),

    # ── Posts ──────────────────────────────────────────────────────────────
    path('posts/',                      views.OrgPostListCreateView.as_view()),
    path('posts/<int:pk>/',             views.OrgPostDetailView.as_view()),

    # ── Job applications ───────────────────────────────────────────────────
    path('posts/<int:post_id>/apply/',        views.JobApplicationCreateView.as_view()),
    path('posts/<int:post_id>/applications/', views.PostApplicationsListView.as_view()),
    path('applications/<int:pk>/status/',     views.ApplicationStatusUpdateView.as_view()),
    path('my-applications/', views.MyApplicationsView.as_view()),
]
